import unicodedata
from telethon.tl.functions.messages import GetDialogFiltersRequest
from telethon.tl.types import DialogFilter, DialogFilterDefault, Channel
from telethon.utils import get_peer_id
from hikka import loader, utils
import logging

logger = logging.getLogger(__name__)

def normalize_text(text):
    """Нормализует текст: заменяет похожие кириллические буквы на латинские"""
    if not text:
        return ""
    text = unicodedata.normalize('NFC', str(text))
    replacements = {
        'А': 'A', 'В': 'B', 'Е': 'E', 'К': 'K', 'М': 'M', 'Н': 'H', 
        'О': 'O', 'Р': 'P', 'С': 'C', 'Т': 'T', 'Х': 'X', 'а': 'a',
        'е': 'e', 'о': 'o', 'р': 'p', 'с': 'c', 'у': 'y', 'х': 'x',
        'Ѕ': 'S', 'І': 'I', 'Ј': 'J', 'ѕ': 's', 'і': 'i', 'ј': 'j'
    }
    for cyr, lat in replacements.items():
        text = text.replace(cyr, lat)
    return text.lower().strip()

def get_folder_title(folder):
    """Безопасно получает название папки из TextWithEntities или строки"""
    if not hasattr(folder, 'title'):
        return None
    title = folder.title
    if hasattr(title, 'text'):
        return title.text
    return str(title) if title else None

@loader.tds
class FolderStatsMod(loader.Module):
    """Статистика по папкам Telegram"""
    
    strings = {
        "name": "FolderStats",
        "no_folder": "❌ Папка с названием «{}» не найдена.\n\n💡 Попробуйте скопировать название из списка выше",
        "folder_info": (
            "📁 <b>Папка:</b> {title}\n"
            "🗂️ <b>Всего чатов:</b> {count}\n"
            "📋 <b>Тип подсчёта:</b> {method}"
        ),
        "exact_count": "Точный (по фильтрам)",
        "included_only": "Только явно добавленные",
        "folders_list": "📂 <b>Ваши папки:</b>\n{list}",
        "folder_item": "• {title}",
        "channel_list_header": "📋 <b>Каналы в папке «{title}»</b> ({count}):\n\n",
        "channel_item": "{num}. <code>{id}</code> – {link}\n{title}\n\n",
        "no_link": "<i>Нет ссылки</i>",
        "no_channels": "❌ В этой папке нет каналов",
        "loading": "⏳ Загружаю информацию о каналах...",
    }

    async def client_ready(self, client, db):
        self.client = client

    async def _get_folder_by_name(self, name):
        """Находит папку по названию с учётом нормализации"""
        folders = await self.client(GetDialogFiltersRequest())
        folders_list = []
        
        for folder in folders.filters:
            if isinstance(folder, DialogFilterDefault):
                continue
            title = get_folder_title(folder)
            if not title:
                continue
            folders_list.append((folder, title))
        
        # Точное совпадение
        for folder, title in folders_list:
            if title.lower() == name.lower():
                return folder, title
        
        # Нормализованное совпадение
        norm_name = normalize_text(name)
        for folder, title in folders_list:
            if normalize_text(title) == norm_name:
                return folder, title
        
        # Подстрока
        for folder, title in folders_list:
            if name.lower() in title.lower():
                return folder, title
                
        return None, None

    async def _get_channels_in_folder(self, folder):
        """Получает список каналов из папки"""
        dialogs = await self.client.get_dialogs(limit=None)
        
        include_peers = getattr(folder, 'include_peers', [])
        exclude_peers = getattr(folder, 'exclude_peers', []) or []
        
        included_ids = set()
        for p in include_peers:
            try:
                included_ids.add(get_peer_id(p))
            except:
                pass
                
        excluded_ids = set()
        for p in exclude_peers:
            try:
                excluded_ids.add(get_peer_id(p))
            except:
                pass
        
        channels = []
        
        # Проверяем фильтры папки
        has_broadcast_filter = getattr(folder, 'broadcasts', False)
        has_rules = any([
            getattr(folder, 'contacts', False),
            getattr(folder, 'non_contacts', False),
            getattr(folder, 'groups', False),
            getattr(folder, 'broadcasts', False),
            getattr(folder, 'bots', False),
            getattr(folder, 'exclude_muted', False),
            getattr(folder, 'exclude_read', False),
            getattr(folder, 'exclude_archived', False)
        ])
        
        for dialog in dialogs:
            entity = dialog.entity
            
            # Проверяем что это канал
            if not isinstance(entity, Channel) or not entity.broadcast:
                continue
            
            try:
                peer_id = get_peer_id(entity)
            except:
                continue
            
            # Проверяем исключения
            if peer_id in excluded_ids:
                continue
            
            # Проверяем явное включение
            if peer_id in included_ids:
                channels.append(entity)
                continue
            
            # Если есть сложные правила - проверяем соответствие
            if has_rules:
                # Проверяем archived
                if getattr(folder, 'exclude_archived', False) and dialog.archived:
                    continue
                    
                # Проверяем muted
                if getattr(folder, 'exclude_muted', False):
                    if dialog.notify_settings and dialog.notify_settings.mute_until:
                        continue
                
                # Проверяем read
                if getattr(folder, 'exclude_read', False) and not dialog.unread_count:
                    continue
                
                # Проверяем что это канал (broadcast)
                if has_broadcast_filter:
                    channels.append(entity)
        
        return channels

    @loader.command(ru_doc="Показать ID и ссылки каналов в папке")
    async def id(self, message):
        """<название папки> - Показать ID каналов и их ссылки"""
        args = utils.get_args_raw(message)
        if not args:
            await utils.answer(message, "❌ Укажите название папки. Пример: <code>.id Каналы</code>")
            return
        
        await utils.answer(message, self.strings["loading"])
        
        folder, title = await self._get_folder_by_name(args)
        if not folder:
            await utils.answer(message, self.strings["no_folder"].format(args))
            return
        
        channels = await self._get_channels_in_folder(folder)
        
        if not channels:
            await utils.answer(message, self.strings["no_channels"])
            return
        
        # Формируем список
        text = self.strings["channel_list_header"].format(title=title, count=len(channels))
        messages = []
        counter = 1
        
        for channel in channels:
            # Получаем ID
            try:
                chat_id = get_peer_id(channel)
            except:
                chat_id = channel.id
            
            # Получаем ссылку
            if channel.username:
                link = f"@{channel.username}"
            else:
                link = self.strings["no_link"]
            
            # Название канала (экранируем HTML)
            channel_title = utils.escape_html(channel.title) if channel.title else "Без названия"
            
            line = self.strings["channel_item"].format(
                num=counter,
                id=chat_id,
                link=link,
                title=channel_title
            )
            
            # Проверяем длину сообщения (разбиваем если > 3800)
            if len(text) + len(line) > 3800:
                messages.append(text)
                text = line
            else:
                text += line
            
            counter += 1
        
        if text:
            messages.append(text)
        
        # Отправляем сообщения
        await utils.answer(message, messages[0])
        for msg in messages[1:]:
            await message.respond(msg)

    @loader.command(ru_doc="Показать количество чатов в папке")
    async def folderstats(self, message):
        """<название папки> - Показать статистику по папке"""
        args = utils.get_args_raw(message)
        
        if not args:
            folders = await self.client(GetDialogFiltersRequest())
            folder_list = []
            for f in folders.filters:
                if isinstance(f, DialogFilterDefault):
                    continue
                t = get_folder_title(f)
                if t:
                    folder_list.append(self.strings["folder_item"].format(title=t))
            
            if not folder_list:
                await utils.answer(message, "📂 У вас нет созданных папок.")
                return
                
            await utils.answer(message, self.strings["folders_list"].format(list="\n".join(folder_list)))
            return

        folder, title = await self._get_folder_by_name(args)
        if not folder:
            await utils.answer(message, self.strings["no_folder"].format(args))
            return

        count, method = await self._count_chats(folder)
        
        await utils.answer(
            message,
            self.strings["folder_info"].format(
                title=title,
                count=count,
                method=method
            )
        )

    async def _count_chats(self, folder):
        """Подсчёт чатов в папке"""
        try:
            dialogs = await self.client.get_dialogs(limit=None)
        except Exception as e:
            return 0, f"Ошибка: {e}"

        include_peers = getattr(folder, 'include_peers', [])
        exclude_peers = getattr(folder, 'exclude_peers', []) or []
        
        has_rules = any([
            getattr(folder, 'contacts', False),
            getattr(folder, 'non_contacts', False),
            getattr(folder, 'groups', False),
            getattr(folder, 'broadcasts', False),
            getattr(folder, 'bots', False),
            getattr(folder, 'exclude_muted', False),
            getattr(folder, 'exclude_read', False),
            getattr(folder, 'exclude_archived', False)
        ])
        
        if not has_rules and include_peers:
            return len(include_peers), self.strings["included_only"]
        
        included_ids = {get_peer_id(p) for p in include_peers if p}
        excluded_ids = {get_peer_id(p) for p in exclude_peers if p}
        
        count = 0
        for dialog in dialogs:
            entity = dialog.entity
            try:
                peer_id = get_peer_id(entity)
            except:
                continue
            
            if peer_id in excluded_ids:
                continue
            
            if peer_id in included_ids:
                count += 1
                continue
            
            if not has_rules:
                continue
            
            is_bot = getattr(entity, 'bot', False)
            is_channel = getattr(entity, 'broadcast', False)
            is_group = (
                getattr(entity, 'megagroup', False) or 
                getattr(entity, 'gigagroup', False) or
                (hasattr(entity, 'participants_count') and not is_channel)
            )
            
            if getattr(folder, 'bots', False) and not is_bot:
                continue
            if getattr(folder, 'broadcasts', False) and not is_channel:
                continue
            if getattr(folder, 'groups', False) and not is_group:
                continue
                
            if getattr(folder, 'exclude_archived', False) and dialog.archived:
                continue
                
            if getattr(folder, 'exclude_muted', False):
                if dialog.notify_settings and dialog.notify_settings.mute_until:
                    continue
                    
            if getattr(folder, 'exclude_read', False) and not dialog.unread_count:
                continue
                
            count += 1
        
        return count, self.strings["exact_count"]

    @loader.command(ru_doc="Алиас для .folderstats")
    async def folders(self, message):
        """<название папки> - Показать количество чатов в папке"""
        await self.folderstats(message)
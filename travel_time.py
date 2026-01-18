# requires: geopy requests
import logging
import importlib
from functools import partial
from .. import loader, utils
from herokutl.tl.types import Message

logger = logging.getLogger(__name__)

@loader.tds
class TravelTimeMod(loader.Module):
    """
    Модуль для расчета времени и расстояния между городами.
    Поддерживает: Авто, Пешком, Велосипед, Самолет (по прямой).
    """
    strings = {
        "name": "TravelTime",
        "menu": "🏙 <b>Калькулятор Путешествий</b>\n\nГотов к расчету маршрута. Нажмите кнопку ниже для начала.",
        "btn_start": "🚀 Выбрать маршрут",
        "btn_cancel": "❌ Отмена",
        "ask_start": "📍 <b>Шаг 1/2:</b> Введите <b>Город отправления</b>:",
        "ask_end": "🏁 <b>Шаг 2/2:</b> Введите <b>Город назначения</b>:",
        "processing": "🔄 <b>Считаю маршруты...</b>\n<i>Откуда: {start}\nКуда: {end}</i>",
        "not_found": "❌ <b>Город не найден:</b> <code>{city}</code>. Попробуйте еще раз.",
        "error": "❌ <b>Ошибка:</b> {error}",
        "cancelled": "❌ <b>Операция отменена.</b>",
        "result_header": "🌍 <b>Маршрут: {start} ➡️ {end}</b>\n\n",
        "res_car": "🚗 <b>На машине:</b> {dist} ({time})\n",
        "res_walk": "🚶 <b>Пешком:</b> {dist} ({time})\n",
        "res_bike": "🚲 <b>На велике:</b> {dist} ({time})\n",
        "res_plane": "✈️ <b>Самолет (прямой):</b> {dist} ({time})\n",
        "est_suffix": "(Примерно)",
        "footer": "\n<i>Данные: OSRM & OpenStreetMap</i>"
    }

    def __init__(self):
        self.geolocator = None
        self.geodesic = None
        self.requests = None
        self.states = {}

    async def client_ready(self, client, db):
        self.client = client
        
        # Импортируем библиотеки, которые установил лоадер
        try:
            from geopy.geocoders import Nominatim
            from geopy.distance import geodesic
            import requests
            
            self.geodesic = geodesic
            self.requests = requests
            self.geolocator = Nominatim(user_agent="heroku_travel_mod_v2")
        except ImportError:
            logger.error("Dependencies not found even after requires tag")

    async def citycmd(self, message: Message):
        """Показать интерактивное меню путешествий"""
        chat_id = utils.get_chat_id(message)

        # Используем inline.form для создания меню
        await self.inline.form(
            text=self.strings("menu"),
            message=message,
            reply_markup=[
                [
                    {
                        "text": self.strings("btn_start"),
                        "callback": partial(self._cb_start, chat_id=chat_id)
                    }
                ]
            ]
        )

    async def _cb_start(self, call, chat_id):
        # Получаем ID сообщения.
        # В Heroku это может быть message object (int id) или inline_message_id (str)
        if hasattr(call, "message") and call.message:
            msg_id = call.message.message_id
        else:
            msg_id = call.inline_message_id

        await call.edit(
            text=self.strings("ask_start"),
            reply_markup=[
                [{"text": self.strings("btn_cancel"), "callback": partial(self._cb_cancel, chat_id=chat_id)}]
            ]
        )

        self.states[chat_id] = {
            "state": "await_start",
            "msg_id": msg_id, # Здесь может быть int или str
            "data": {}
        }

    async def _cb_cancel(self, call, chat_id):
        if chat_id in self.states:
            del self.states[chat_id]
        await call.edit(text=self.strings("cancelled"))

    async def _update_bot_message(self, chat_id, msg_id, text, reply_markup=None):
        """Хелпер для безопасного обновления сообщения бота с учетом типа ID"""
        try:
            if isinstance(msg_id, str):
                # Если ID строковый, это inline_message_id
                await self.inline.bot.edit_message_text(
                    inline_message_id=msg_id,
                    text=text,
                    reply_markup=reply_markup
                )
            else:
                # Если ID числовой, нужны chat_id и message_id
                await self.inline.bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=msg_id,
                    text=text,
                    reply_markup=reply_markup
                )
            return True
        except Exception as e:
            logger.error(f"Failed to update UI: {e}")
            return False

    async def watcher(self, message: Message):
        if not isinstance(message, Message):
            return

        try:
            chat_id = utils.get_chat_id(message)
        except Exception:
            return

        if chat_id not in self.states:
            return

        state_data = self.states[chat_id]
        state = state_data["state"]

        # Пропускаем входящие сообщения (нам нужны только от владельца)
        if not getattr(message, "out", False) or not getattr(message, "text", None):
            return

        # Игнорируем команды
        if message.text.startswith((".", "/")):
            return

        bot_msg_id = state_data.get("msg_id")
        
        next_text = ""
        # Кнопка отмены
        next_markup = self.inline.generate_markup([
            [{"text": self.strings("btn_cancel"), "callback": partial(self._cb_cancel, chat_id=chat_id)}]
        ])
        
        should_calculate = False

        # Логика состояний
        if state == "await_start":
            city_name = message.text.strip()
            location = await self._get_location(city_name)
            
            try:
                await message.delete()
            except Exception:
                pass

            if not location:
                next_text = self.strings("not_found").format(city=city_name)
            else:
                self.states[chat_id]["data"]["start"] = {
                    "name": location.address.split(",")[0],
                    "lat": location.latitude,
                    "lon": location.longitude,
                    "full_address": location.address
                }
                self.states[chat_id]["state"] = "await_end"
                next_text = self.strings("ask_end")

        elif state == "await_end":
            city_name = message.text.strip()
            location = await self._get_location(city_name)
            
            try:
                await message.delete()
            except Exception:
                pass

            if not location:
                next_text = self.strings("not_found").format(city=city_name)
            else:
                self.states[chat_id]["data"]["end"] = {
                    "name": location.address.split(",")[0],
                    "lat": location.latitude,
                    "lon": location.longitude
                }
                next_text = self.strings("processing").format(
                    start=self.states[chat_id]["data"]["start"]["name"],
                    end=location.address.split(",")[0]
                )
                should_calculate = True

        # Обновляем интерфейс через БОТА с проверкой типа ID
        if bot_msg_id:
            success = await self._update_bot_message(chat_id, bot_msg_id, next_text, next_markup)
            if not success:
                # Если сообщение удалено, сбрасываем состояние
                del self.states[chat_id]
                return

        if should_calculate:
            start_data = self.states[chat_id]["data"]["start"]
            end_data = self.states[chat_id]["data"]["end"]
            
            report = await self._calculate_routes(start_data, end_data)
            
            # Финальное обновление (убираем кнопки)
            success = await self._update_bot_message(chat_id, bot_msg_id, report, None)
            
            if not success:
                 # Если не вышло отредактировать (например, старое сообщение удалено), отправляем новое
                await utils.answer(message, report)
            
            del self.states[chat_id]

    async def _get_location(self, query):
        if not self.geolocator:
            return None
        try:
            return await utils.run_sync(
                self.geolocator.geocode, 
                query, 
                language="ru"
            )
        except Exception:
            return None

    async def _calculate_routes(self, start, end):
        results = []
        
        c1 = (start["lat"], start["lon"])
        c2 = (end["lat"], end["lon"])
        
        if self.geodesic:
            dist_plane_km = self.geodesic(c1, c2).kilometers
            time_plane_h = dist_plane_km / 800 + 0.5 
            results.append(self.strings("res_plane").format(
                dist=f"{dist_plane_km:.1f} км",
                time=self._fmt_time(time_plane_h * 3600)
            ))
        else:
            dist_plane_km = 0

        osrm_car = await self._query_osrm(c1, c2, "driving")
        if osrm_car:
            results.append(self.strings("res_car").format(
                dist=f"{osrm_car['dist']:.1f} км",
                time=self._fmt_time(osrm_car['duration'])
            ))
        elif dist_plane_km > 0:
            results.append(self.strings("res_car").format(
                dist=f"~{dist_plane_km * 1.3:.1f} км",
                time=self._fmt_time((dist_plane_km * 1.3 / 70) * 3600) + " " + self.strings("est_suffix")
            ))

        osrm_bike = await self._query_osrm(c1, c2, "cycling")
        if osrm_bike:
            results.append(self.strings("res_bike").format(
                dist=f"{osrm_bike['dist']:.1f} км",
                time=self._fmt_time(osrm_bike['duration'])
            ))

        osrm_walk = await self._query_osrm(c1, c2, "walking")
        if osrm_walk:
            results.append(self.strings("res_walk").format(
                dist=f"{osrm_walk['dist']:.1f} км",
                time=self._fmt_time(osrm_walk['duration'])
            ))

        final_text = self.strings("result_header").format(
            start=start["name"],
            end=end["name"]
        ) + "".join(results) + self.strings("footer")

        return final_text

    async def _query_osrm(self, c1, c2, profile):
        if not self.requests:
            return None
            
        url = f"http://router.project-osrm.org/route/v1/{profile}/{c1[1]},{c1[0]};{c2[1]},{c2[0]}?overview=false"
        try:
            r = await utils.run_sync(self.requests.get, url, timeout=5)
            data = r.json()
            if data["code"] == "Ok":
                route = data["routes"][0]
                return {
                    "dist": route["distance"] / 1000.0,
                    "duration": route["duration"]
                }
        except Exception:
            pass
        return None

    def _fmt_time(self, seconds):
        if not seconds:
            return "??"
        m, s = divmod(int(seconds), 60)
        h, m = divmod(m, 60)
        d, h = divmod(h, 24)
        
        parts = []
        if d > 0: parts.append(f"{d}д")
        if h > 0: parts.append(f"{h}ч")
        if m > 0: parts.append(f"{m}м")
        
        if not parts:
            return "< 1м"
        return " ".join(parts)
from flask import Flask
import threading
import logging
import os
import json
import re
import time
import asyncio
import ssl
import urllib3
from datetime import datetime, timedelta
from telegram import Update, InputFile
from telegram.ext import Application, CommandHandler, MessageHandler, filters
from gigachat import GigaChat
from gigachat.models import Chat, Messages, MessagesRole
from telegram.error import TimedOut, NetworkError
import matplotlib.pyplot as plt
import io

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# === Flask-обёртка для Render ===
flask_app = Flask('')
@flask_app.route('/')
def home():
    return "Бот работает!"

def run_web():
    flask_app.run(host='0.0.0.0', port=10000)

# === Переменные окружения ===
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
GIGACHAT_CREDENTIALS = os.getenv("GIGACHAT_CREDENTIALS")
if not TELEGRAM_TOKEN or not GIGACHAT_CREDENTIALS:
    raise ValueError("Не заданы TELEGRAM_TOKEN или GIGACHAT_CREDENTIALS")

# === GigaChat ===
ssl_context = ssl.create_default_context()
ssl_context.check_hostname = False
ssl_context.verify_mode = ssl.CERT_NONE
client = GigaChat(
    credentials=GIGACHAT_CREDENTIALS,
    verify_ssl_certs=False,
    model="GigaChat-2",
    timeout=60,
    ssl_context=ssl_context
)

# === Функции работы с данными ===
def get_user_files(user_id):
    return {
        "health": f"health_data_{user_id}.json",
        "food": f"food_calories_{user_id}.json"
    }

def load_data(user_id):
    files = get_user_files(user_id)
    if os.path.exists(files["health"]):
        with open(files["health"], 'r', encoding='utf-8') as f:
            return json.load(f)
    return {"weight": [], "sleep": [], "meals": [], "episodes": [], "water": [], "workouts": [], "goal": None, "pressure": []}

def save_data(user_id, data):
    files = get_user_files(user_id)
    with open(files["health"], 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def load_food_calories(user_id):
    files = get_user_files(user_id)
    if os.path.exists(files["food"]):
        with open(files["food"], 'r', encoding='utf-8') as f:
            return json.load(f)
    return {
        "гречка": 130, "рис": 130, "овсянка": 110, "макароны": 140,
        "курица": 165, "говядина": 250, "свинина": 300, "рыба": 200,
        "яйцо": 75, "творог": 120, "молоко": 60, "кефир": 50,
        "хлеб": 250, "банан": 90, "яблоко": 50, "апельсин": 45,
        "картофель": 80, "овощи": 30, "суп": 150
    }

def save_food_calories(user_id, food_data):
    files = get_user_files(user_id)
    with open(files["food"], 'w', encoding='utf-8') as f:
        json.dump(food_data, f, ensure_ascii=False, indent=2)

def estimate_calories(user_id, text):
    food_calories = load_food_calories(user_id)
    text_lower = text.lower()
    for food, cal in food_calories.items():
        if food in text_lower:
            match = re.search(r'(\d+)\s*г', text)
            if match:
                grams = int(match.group(1))
                return int((cal * grams / 100))
            else:
                return int(cal)
    try:
        chat = Chat(
            messages=[
                Messages(role=MessagesRole.SYSTEM, content="Ты — помощник по питанию. Назови калорийность продукта в ккал на 100 грамм. Ответь только числом, например: 250."),
                Messages(role=MessagesRole.USER, content=f"Сколько калорий в 100 граммах {text}?")
            ],
            temperature=0.1,
            max_tokens=50
        )
        response = client.chat(chat)
        answer = response.choices[0].message.content
        match = re.search(r'(\d+)', answer)
        if match:
            calories = int(match.group(1))
            food_calories[text_lower] = calories
            save_food_calories(user_id, food_calories)
            match_weight = re.search(r'(\d+)\s*г', text)
            if match_weight:
                grams = int(match_weight.group(1))
                return int(calories * grams / 100)
            else:
                return calories
        else:
            return 0
    except Exception as e:
        logging.error(f"Ошибка GigaChat: {e}")
        return 0

SYSTEM_PROMPT = """
Ты — персональный health-коуч. Помогаешь пациенту с синдромом Жильбера.
Рост 179 см, вес 103 кг. Цель — безопасное снижение веса.
НЕ рекомендуй голодание, кофе, большие дозы парацетамола.
Давай короткие, понятные ответы без воды.
"""

def analyze_stats(user_data):
    now = datetime.now()
    week_ago = now - timedelta(days=7)
    recent_weight = [w for w in user_data["weight"] if datetime.fromisoformat(w["date"]) >= week_ago]
    recent_sleep = [s for s in user_data["sleep"] if datetime.fromisoformat(s["date"]) >= week_ago]
    recent_meals = [m for m in user_data["meals"] if datetime.fromisoformat(m["date"]) >= week_ago]
    recent_episodes = [e for e in user_data["episodes"] if datetime.fromisoformat(e["date"]) >= week_ago]
    recent_water = [w for w in user_data.get("water", []) if datetime.fromisoformat(w["date"]) >= week_ago]
    advice = []
    if recent_weight:
        first = recent_weight[0]["value"]
        last = recent_weight[-1]["value"]
        if last > first: advice.append(f"⚠️ Вес вырос на {last - first:.1f} кг.")
        elif last < first: advice.append(f"✅ Вес снизился на {first - last:.1f} кг.")
        else: advice.append("⚖️ Вес стабилен.")
    else: advice.append("📝 Нет данных по весу.")
    if recent_sleep:
        avg_sleep = sum(s["value"] for s in recent_sleep) / len(recent_sleep)
        if avg_sleep < 6: advice.append("⚠️ Недосып (менее 6 ч).")
        elif avg_sleep < 7: advice.append("😴 Сон 6-7 ч — нормально.")
        else: advice.append("✅ Сон в норме.")
    else: advice.append("📝 Нет данных по сну.")
    if recent_episodes: advice.append(f"⚠️ Эпизодов: {len(recent_episodes)} за неделю.")
    else: advice.append("✅ Эпизодов не было.")
    if recent_water:
        total_water = sum(w["value"] for w in recent_water)
        if total_water < 14000: advice.append("💧 Пейте больше воды (минимум 2 л в день).")
        else: advice.append("💧 Воды достаточно.")
    else: advice.append("📝 Записывайте воду командой `вода 200`.")
    total_cal = 0
    for meal in recent_meals: total_cal += meal.get("calories", 0)
    if recent_meals:
        avg_cal = total_cal / len(recent_meals)
        advice.append(f"🍽️ Средняя калорийность: ~{avg_cal:.0f} ккал за приём.")
    return "\n".join(advice)

def generate_weight_chart(weight_data):
    if len(weight_data) < 2: return None
    dates = [datetime.fromisoformat(w["date"]) for w in weight_data]
    values = [w["value"] for w in weight_data]
    plt.figure(figsize=(6, 4))
    plt.plot(dates, values, marker='o', color='blue')
    plt.title("Динамика веса")
    plt.xlabel("Дата")
    plt.ylabel("Вес, кг")
    plt.grid(True)
    img = io.BytesIO()
    plt.savefig(img, format='png')
    img.seek(0)
    plt.close()
    return img

def generate_sleep_chart(sleep_data):
    if len(sleep_data) < 2: return None
    dates = [datetime.fromisoformat(s["date"]) for s in sleep_data]
    values = [s["value"] for s in sleep_data]
    plt.figure(figsize=(6, 4))
    plt.bar(dates, values, color='green')
    plt.axhline(y=7, color='red', linestyle='--', label='Норма (7 ч)')
    plt.title("Сон за неделю")
    plt.xlabel("Дата")
    plt.ylabel("Часы")
    plt.legend()
    plt.grid(True)
    img = io.BytesIO()
    plt.savefig(img, format='png')
    img.seek(0)
    plt.close()
    return img

def generate_calories_chart(meals_data, days=7):
    if not meals_data: return None
    now = datetime.now()
    start_date = now - timedelta(days=days)
    daily_calories = {}
    for meal in meals_data:
        meal_date = datetime.fromisoformat(meal["date"]).date()
        if meal_date >= start_date.date():
            daily_calories[meal_date] = daily_calories.get(meal_date, 0) + meal.get("calories", 0)
    if not daily_calories: return None
    sorted_dates = sorted(daily_calories.keys())
    values = [daily_calories[d] for d in sorted_dates]
    plt.figure(figsize=(6, 4))
    plt.bar(sorted_dates, values, color='orange', alpha=0.7)
    plt.axhline(y=1900, color='red', linestyle='--', linewidth=2, label='Цель (1800-2000 ккал)')
    plt.axhline(y=1800, color='red', linestyle=':', linewidth=1, alpha=0.5)
    plt.axhline(y=2000, color='red', linestyle=':', linewidth=1, alpha=0.5)
    plt.title(f"Калорийность за {days} дней")
    plt.xlabel("Дата")
    plt.ylabel("Калории, ккал")
    plt.legend()
    plt.grid(True, alpha=0.3)
    plt.xticks(rotation=45)
    plt.tight_layout()
    img = io.BytesIO()
    plt.savefig(img, format='png', dpi=100)
    img.seek(0)
    plt.close()
    return img

def generate_water_chart(water_data, days=7):
    if not water_data: return None
    now = datetime.now()
    start_date = now - timedelta(days=days)
    daily_water = {}
    for w in water_data:
        w_date = datetime.fromisoformat(w["date"]).date()
        if w_date >= start_date.date():
            daily_water[w_date] = daily_water.get(w_date, 0) + w["value"]
    if not daily_water: return None
    sorted_dates = sorted(daily_water.keys())
    values = [daily_water[d] for d in sorted_dates]
    plt.figure(figsize=(6, 4))
    plt.bar(sorted_dates, values, color='blue', alpha=0.7)
    plt.axhline(y=2000, color='red', linestyle='--', linewidth=2, label='Норма (2000 мл)')
    plt.title(f"Вода за {days} дней")
    plt.xlabel("Дата")
    plt.ylabel("Вода, мл")
    plt.legend()
    plt.grid(True, alpha=0.3)
    plt.xticks(rotation=45)
    plt.tight_layout()
    img = io.BytesIO()
    plt.savefig(img, format='png', dpi=100)
    img.seek(0)
    plt.close()
    return img

def generate_workout_chart(workout_data, days=7):
    if not workout_data: return None
    now = datetime.now()
    start_date = now - timedelta(days=days)
    daily_workouts = {}
    for w in workout_data:
        w_date = datetime.fromisoformat(w["date"]).date()
        if w_date >= start_date.date():
            duration = w.get("duration", 0)
            daily_workouts[w_date] = daily_workouts.get(w_date, 0) + duration
    if not daily_workouts: return None
    sorted_dates = sorted(daily_workouts.keys())
    values = [daily_workouts[d] for d in sorted_dates]
    plt.figure(figsize=(6, 4))
    plt.bar(sorted_dates, values, color='green', alpha=0.7)
    plt.title(f"Тренировки за {days} дней")
    plt.xlabel("Дата")
    plt.ylabel("Длительность, мин")
    plt.grid(True, alpha=0.3)
    plt.xticks(rotation=45)
    plt.tight_layout()
    img = io.BytesIO()
    plt.savefig(img, format='png', dpi=100)
    img.seek(0)
    plt.close()
    return img

def generate_pressure_chart(pressure_data):
    if len(pressure_data) < 2: return None
    sorted_data = sorted(pressure_data, key=lambda x: x["date"])
    dates = [datetime.fromisoformat(d["date"]) for d in sorted_data]
    sys_vals = [d["systolic"] for d in sorted_data]
    dia_vals = [d["diastolic"] for d in sorted_data]
    plt.figure(figsize=(6, 4))
    plt.plot(dates, sys_vals, marker='o', label='Систолическое', color='red')
    plt.plot(dates, dia_vals, marker='s', label='Диастолическое', color='blue')
    plt.title("Динамика давления")
    plt.xlabel("Дата")
    plt.ylabel("Давление, мм рт. ст.")
    plt.legend()
    plt.grid(True)
    plt.xticks(rotation=45)
    plt.tight_layout()
    img = io.BytesIO()
    plt.savefig(img, format='png')
    img.seek(0)
    plt.close()
    return img

# === Обработчики ===
async def start(update, context):
    await update.message.reply_text(
        "👋 Привет! Я твой помощник по здоровью.\n\n"
        "📝 Команды:\n"
        "• `вес 102.5` — записать вес\n"
        "• `спал 7.5` — записать сон\n"
        "• `ел гречка 150г` — записать еду (+калории)\n"
        "• `вода 200` — записать воду (мл)\n"
        "• `эпизод` — записать круги перед глазами\n"
        "• `давление 150/96` — записать давление\n"
        "• `давление 150/96 72` — давление + пульс\n"
        "• `давление` — статистика давления за неделю\n"
        "• `/goal 85` — установить целевой вес\n"
        "• `/progress` — прогресс к цели\n"
        "• `/report` — ежедневный отчёт\n"
        "• `/graf` — графики веса и сна\n"
        "• `/graf_pressure` — график давления\n"
        "• `/graf_cal` — график калорий\n"
        "• `/graf_water` — график воды\n"
        "• `/graf_workout` — график тренировок\n"
        "• `/stats` — анализ за неделю\n"
        "• `/calories` — калории за сегодня"
    )

async def handle_weight(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    text = update.message.text
    match = re.search(r'(\d+(?:\.\d+)?)', text)
    if match:
        weight = float(match.group(1))
        data["weight"].append({"date": datetime.now().isoformat(), "value": weight})
        save_data(user_id, data)
        await update.message.reply_text(f"✅ Записал: вес {weight} кг")
    else:
        await update.message.reply_text("❌ Напиши например: `вес 102.5`")

async def handle_sleep(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    text = update.message.text
    match = re.search(r'(\d+(?:\.\d+)?)', text)
    if match:
        hours = float(match.group(1))
        data["sleep"].append({"date": datetime.now().isoformat(), "value": hours})
        save_data(user_id, data)
        msg = f"✅ Записал: сон {hours} ч"
        if hours < 6: msg += "\n⚠️ Недосып — триггер эпизодов."
        await update.message.reply_text(msg)
    else:
        await update.message.reply_text("❌ Напиши например: `спал 7.5`")

async def handle_meal(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    text = update.message.text
    meal_text = re.sub(r'^(ел|ела|съел|съела|еда)\s*', '', text, flags=re.IGNORECASE).strip()
    calories = estimate_calories(user_id, meal_text)
    data["meals"].append({"date": datetime.now().isoformat(), "description": meal_text, "calories": calories})
    save_data(user_id, data)
    today = datetime.now().date()
    today_meals = [m for m in data["meals"] if datetime.fromisoformat(m["date"]).date() == today]
    total_cal = sum(m.get("calories", 0) for m in today_meals)
    await update.message.reply_text(f"🍽️ Записал: {meal_text}\n📊 Калорийность: ~{calories} ккал\n🔥 Всего за сегодня: {total_cal} ккал")

async def handle_water(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    text = update.message.text
    match = re.search(r'(\d+)', text)
    if match:
        ml = int(match.group(1))
        data.setdefault("water", []).append({"date": datetime.now().isoformat(), "value": ml})
        save_data(user_id, data)
        today_water = sum(w["value"] for w in data["water"] if datetime.fromisoformat(w["date"]).date() == datetime.now().date())
        await update.message.reply_text(f"💧 Записал: {ml} мл воды\nВсего сегодня: {today_water} мл")
    else:
        await update.message.reply_text("❌ Напиши например: `вода 200`")

async def handle_episode(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    data["episodes"].append({"date": datetime.now().isoformat()})
    save_data(user_id, data)
    await update.message.reply_text("✅ Эпизод записан.")

async def handle_workout(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    text = update.message.text.lower()
    if "бег" in text:
        workout_type = "бег"
    elif "ходьб" in text or "шаг" in text:
        workout_type = "ходьба"
    elif "силов" in text:
        workout_type = "силовая"
    elif "вело" in text or "велосипед" in text:
        workout_type = "велосипед"
    else:
        await update.message.reply_text("❌ Не понял тип. Пиши: `бег 30`, `ходьба 40`, `силовая 25`")
        return
    match = re.search(r'(\d+)', text)
    if match:
        duration = int(match.group(1))
    else:
        await update.message.reply_text("❌ Не понял время. Пиши например: `бег 30`")
        return
    data.setdefault("workouts", []).append({"date": datetime.now().isoformat(), "type": workout_type, "duration": duration})
    save_data(user_id, data)
    await update.message.reply_text(f"🏃 Записал: {workout_type} — {duration} мин")

async def handle_pressure(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    text = update.message.text.strip()
    match = re.match(r'^давление\s+(\d+)/(\d+)(?:\s+(\d+))?', text, re.IGNORECASE)
    if match:
        systolic = int(match.group(1))
        diastolic = int(match.group(2))
        pulse = int(match.group(3)) if match.group(3) else None
        record = {"date": datetime.now().isoformat(), "systolic": systolic, "diastolic": diastolic}
        if pulse is not None: record["pulse"] = pulse
        data.setdefault("pressure", []).append(record)
        save_data(user_id, data)
        reply = f"✅ Записал: давление {systolic}/{diastolic}"
        if pulse: reply += f", пульс {pulse}"
        await update.message.reply_text(reply)
    else:
        now = datetime.now()
        week_ago = now - timedelta(days=7)
        pressure_data = data.get("pressure", [])
        recent = [p for p in pressure_data if datetime.fromisoformat(p["date"]) >= week_ago]
        if not recent:
            await update.message.reply_text("📝 Нет данных о давлении за неделю.")
            return
        sys_vals = [p["systolic"] for p in recent]
        dia_vals = [p["diastolic"] for p in recent]
        pulse_vals = [p.get("pulse") for p in recent if p.get("pulse") is not None]
        avg_sys = sum(sys_vals) / len(sys_vals)
        avg_dia = sum(dia_vals) / len(dia_vals)
        avg_pulse = sum(pulse_vals) / len(pulse_vals) if pulse_vals else None
        reply = f"📊 **Давление за неделю**\n• Среднее систолическое: {avg_sys:.0f}\n• Среднее диастолическое: {avg_dia:.0f}"
        if avg_pulse: reply += f"\n• Средний пульс: {avg_pulse:.0f}"
        await update.message.reply_text(reply)

async def show_calories(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    today = datetime.now().date()
    today_meals = [m for m in data["meals"] if datetime.fromisoformat(m["date"]).date() == today]
    total_cal = sum(m.get("calories", 0) for m in today_meals)
    if today_meals:
        meal_list = "\n".join([f"- {m['description']} ({m.get('calories', 0)} ккал)" for m in today_meals])
        await update.message.reply_text(f"🍽️ **Калории за сегодня**\n\n{meal_list}\n\n🔥 **Итого: {total_cal} ккал**")
    else:
        await update.message.reply_text("📝 Сегодня ещё не было записей о еде.")

async def show_workouts(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    now = datetime.now()
    week_ago = now - timedelta(days=7)
    recent = [w for w in data.get("workouts", []) if datetime.fromisoformat(w["date"]) >= week_ago]
    if not recent:
        await update.message.reply_text("📝 За неделю не было тренировок.")
        return
    types_count = {}
    total_min = 0
    for w in recent:
        w_type = w.get("type", "другое")
        types_count[w_type] = types_count.get(w_type, 0) + 1
        total_min += w.get("duration", 0)
    report = "🏃 **Тренировки за неделю**\n\n"
    for t, count in types_count.items(): report += f"• {t}: {count} раз\n"
    report += f"\n⏱️ Всего: {total_min} минут"
    if total_min > 0: report += f"\n📊 Средняя нагрузка: ~{total_min / 7:.0f} мин/день"
    await update.message.reply_text(report)

async def show_stats(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    report = analyze_stats(data)
    await update.message.reply_text(f"📊 **Анализ за неделю**\n\n{report}")

async def show_report(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    today = datetime.now().date()
    today_weight = None
    for w in data["weight"]:
        if datetime.fromisoformat(w["date"]).date() == today:
            today_weight = w["value"]; break
    today_sleep = None
    for s in data["sleep"]:
        if datetime.fromisoformat(s["date"]).date() == today:
            today_sleep = s["value"]; break
    today_meals = [m for m in data["meals"] if datetime.fromisoformat(m["date"]).date() == today]
    total_cal = sum(m.get("calories", 0) for m in today_meals)
    today_water = sum(w["value"] for w in data.get("water", []) if datetime.fromisoformat(w["date"]).date() == today)
    today_workouts = [w for w in data.get("workouts", []) if datetime.fromisoformat(w["date"]).date() == today]
    total_workout_min = sum(w.get("duration", 0) for w in today_workouts)
    today_pressure = [p for p in data.get("pressure", []) if datetime.fromisoformat(p["date"]).date() == today]
    goal = data.get("goal")
    progress_text = ""
    if goal and today_weight:
        diff = today_weight - goal
        if diff > 0: progress_text = f"⏳ Осталось: {diff:.1f} кг"
        elif diff < 0: progress_text = f"✅ Ниже цели на {abs(diff):.1f} кг! 💪"
        else: progress_text = "🎯 Цель достигнута! 🎉"
    report = f"📊 **Ежедневный отчёт**\n📅 {today.strftime('%d.%m.%Y')}\n\n"
    report += f"⚖️ Вес: {today_weight if today_weight else 'не записан'}\n"
    report += f"😴 Сон: {today_sleep if today_sleep else 'не записан'}\n\n"
    if today_meals:
        report += "🍽️ Еда:\n" + "\n".join([f"   • {m['description']} — {m.get('calories', 0)} ккал" for m in today_meals]) + "\n"
        report += f"🔥 Всего калорий: {total_cal} ккал\n"
    else:
        report += "🍽️ Еда: не записана\n"
    report += f"\n💧 Вода: {today_water} мл" + (" (✅ норма: 2000 мл)" if today_water >= 2000 else " (⚠️ норма: 2000 мл)") + "\n"
    if today_workouts:
        report += "🏃 Тренировки:\n" + "\n".join([f"   • {w['type']} — {w['duration']} мин" for w in today_workouts]) + "\n"
        report += f"⏱️ Всего: {total_workout_min} мин\n"
    else:
        report += "🏃 Тренировки: не было\n"
    if today_pressure:
        last = today_pressure[-1]
        report += f"❤️ Давление: {last['systolic']}/{last['diastolic']}" + (f", пульс {last['pulse']}" if "pulse" in last else "")
    else:
        report += "❤️ Давление: не записано"
    if progress_text:
        report += f"\n\n🎯 {progress_text}"
    elif goal:
        report += f"\n\n🎯 Цель: {goal} кг (запиши вес)"
    await update.message.reply_text(report)

async def show_charts(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    img = generate_weight_chart(data["weight"])
    if img: await update.message.reply_photo(photo=InputFile(img, filename="weight.png"), caption="📈 Динамика веса")
    else: await update.message.reply_text("📝 Недостаточно данных для графика веса.")
    img2 = generate_sleep_chart(data["sleep"])
    if img2: await update.message.reply_photo(photo=InputFile(img2, filename="sleep.png"), caption="📊 График сна")
    else: await update.message.reply_text("📝 Недостаточно данных для графика сна.")

async def show_calories_chart(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    if not data.get("meals"): return await update.message.reply_text("📝 Нет данных о еде.")
    img = generate_calories_chart(data["meals"], days=7)
    if img: await update.message.reply_photo(photo=InputFile(img, filename="calories.png"), caption="📊 Калорийность за неделю\n🟢 Цель: 1800-2000 ккал/день")
    else: await update.message.reply_text("📝 Недостаточно данных.")

async def show_water_chart(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    if not data.get("water"): return await update.message.reply_text("📝 Нет данных о воде.")
    img = generate_water_chart(data["water"], days=7)
    if img: await update.message.reply_photo(photo=InputFile(img, filename="water.png"), caption="💧 Вода за неделю\n🔴 Норма: 2000 мл/день")
    else: await update.message.reply_text("📝 Недостаточно данных.")

async def show_workout_chart(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    if not data.get("workouts"): return await update.message.reply_text("📝 Нет данных о тренировках.")
    img = generate_workout_chart(data["workouts"], days=7)
    if img: await update.message.reply_photo(photo=InputFile(img, filename="workout.png"), caption="🏃 Тренировки за неделю")
    else: await update.message.reply_text("📝 Недостаточно данных.")

async def show_pressure_chart(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    pressure_data = data.get("pressure", [])
    if len(pressure_data) < 2: return await update.message.reply_text("📝 Недостаточно данных для графика давления (минимум 2 записи).")
    img = generate_pressure_chart(pressure_data)
    if img: await update.message.reply_photo(photo=InputFile(img, filename="pressure.png"), caption="📈 Динамика давления")
    else: await update.message.reply_text("❌ Не удалось построить график.")

async def set_goal(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    text = update.message.text
    match = re.search(r'(\d+(?:\.\d+)?)', text)
    if match:
        goal = float(match.group(1))
        data["goal"] = goal
        save_data(user_id, data)
        await update.message.reply_text(f"🎯 Целевой вес установлен: {goal} кг")
    else: await update.message.reply_text("❌ Напиши например: `/goal 85`")

async def show_progress(update, context):
    user_id = update.effective_user.id
    data = load_data(user_id)
    goal = data.get("goal")
    if not goal: return await update.message.reply_text("📝 Цель не установлена. Используй `/goal 85`")
    if not data["weight"]: return await update.message.reply_text("📝 Нет данных о весе.")
    current = data["weight"][-1]["value"]
    diff = current - goal
    if diff > 0: status = f"⏳ Осталось сбросить: {diff:.1f} кг"
    elif diff < 0: status = f"✅ Ты уже ниже цели на {abs(diff):.1f} кг! 💪"
    else: status = "🎯 Ты достиг цели! 🎉"
    await update.message.reply_text(f"📊 **Прогресс к цели**\n\n🎯 Цель: {goal} кг\n⚖️ Текущий вес: {current} кг\n{status}")

async def handle_message(update, context):
    # Простая заглушка — если бот не распознал команду
    await update.message.reply_text("Я не понял команду. Напиши /start для списка команд.")

async def send_reminders(app):
    while True:
        now = datetime.now()
        if now.hour in [8, 10, 12, 14, 16, 18, 20] and now.minute == 0:
            await app.bot.send_message(chat_id=1320564326, text="💧 Напоминание: выпей стакан воды!")
        if now.hour == 9 and now.minute == 0:
            await app.bot.send_message(chat_id=1320564326, text="🌅 Доброе утро! Запиши вес и сон.")
        await asyncio.sleep(60)

def main():
    while True:
        try:
            app = Application.builder().token(TELEGRAM_TOKEN).build()
            app.add_handler(CommandHandler("start", start))
            app.add_handler(CommandHandler("goal", set_goal))
            app.add_handler(CommandHandler("progress", show_progress))
            app.add_handler(CommandHandler("report", show_report))
            app.add_handler(CommandHandler("graf", show_charts))
            app.add_handler(CommandHandler("graf_pressure", show_pressure_chart))
            app.add_handler(CommandHandler("graf_cal", show_calories_chart))
            app.add_handler(CommandHandler("graf_water", show_water_chart))
            app.add_handler(CommandHandler("graf_workout", show_workout_chart))
            app.add_handler(CommandHandler("stats", show_stats))
            app.add_handler(CommandHandler("calories", show_calories))
            app.add_handler(CommandHandler("activity", show_workouts))
            app.add_handler(MessageHandler(filters.Regex(r'^(вес|weight)\s+'), handle_weight))
            app.add_handler(MessageHandler(filters.Regex(r'^(спал|sleep)\s+'), handle_sleep))
            app.add_handler(MessageHandler(filters.Regex(r'^(ел|ела|съел|съела|еда)\s+'), handle_meal))
            app.add_handler(MessageHandler(filters.Regex(r'^(вода|water)\s+'), handle_water))
            app.add_handler(MessageHandler(filters.Regex(r'^(эпизод|круги)\s*$'), handle_episode))
            app.add_handler(MessageHandler(filters.Regex(r'^(бег|ходьб|силов|вело)\s*\d+'), handle_workout))
            app.add_handler(MessageHandler(filters.Regex(r'^давление\s*'), handle_pressure))
            app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

            # Flask-сервер
            threading.Thread(target=run_web, daemon=True).start()

            # Напоминания
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.create_task(send_reminders(app))

            app.run_polling()
            break
        except Exception as e:
            logging.error(f"Ошибка: {e}")
            time.sleep(10)
            continue

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
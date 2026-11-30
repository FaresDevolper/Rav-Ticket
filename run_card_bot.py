# تشغيل تجريبي لبوت البطاقة فقط (يحمّل song_card.py)
# الاستخدام:  set DISCORD_TOKEN=...   ثم   python run_card_bot.py
import os
import sys
import discord
from discord.ext import commands

TOKEN = os.getenv("DISCORD_TOKEN")
if not TOKEN:
    sys.exit("حط التوكن أول:  set DISCORD_TOKEN=توكنك")

print("discord.py", discord.__version__)
if not hasattr(discord.ui, "LayoutView"):
    sys.exit('نسخة discord.py قديمة. نفّذ:  python -m pip install -U "discord.py>=2.6.0"')

intents = discord.Intents.default()
intents.message_content = True  # لازم تفعله كمان من Developer Portal
bot = commands.Bot(command_prefix="!", intents=intents)


@bot.event
async def setup_hook():
    await bot.load_extension("song_card")
    print("✅ تم تحميل song_card")


@bot.event
async def on_ready():
    print(f"✅ دخل باسم {bot.user} | السيرفرات: {[g.name for g in bot.guilds]}")


bot.run(TOKEN)

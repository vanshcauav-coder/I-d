import os
import json
import html
import logging
import qrcode
import threading
import asyncio
from io import BytesIO
from datetime import datetime, timedelta
from flask import Flask
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from PIL import Image, ImageDraw, ImageFont
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

# ============================================================
# CONFIGURATION
# ============================================================
BOT_TOKEN = "8600969390:AAFcmAcQEE3euK4uDxtSMlHZ_4GwPPHI7xs"
API_URL = "https://api.vectorxo.online/lookup"
API_KEY = "vectorxo"
OWNER_ID = 8586849798
OWNER_USERNAME = "@venom_xhere"
DEVELOPER = "@venom_xhere"
UPI_ID = "vanshx44@airtel"
PORT = int(os.environ.get("PORT", 10000))

# Files
USERS_FILE = "users.json"
PENDING_FILE = "pending.json"

# Max recursion depth for alternate numbers
MAX_ALT_DEPTH = 3
# Max concurrent API calls
MAX_WORKERS = 10

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

flask_app = Flask(__name__)


# ============================================================
# FILE STORAGE
# ============================================================
def load_json(filepath, default):
    try:
        with open(filepath, "r") as f:
            return json.load(f)
    except:
        return default

def save_json(filepath, data):
    with open(filepath, "w") as f:
        json.dump(data, f, indent=2)

def get_users():
    return load_json(USERS_FILE, {})

def save_users(users):
    save_json(USERS_FILE, users)

def get_pending():
    return load_json(PENDING_FILE, {})

def save_pending(pending):
    save_json(PENDING_FILE, pending)


# ============================================================
# FAST RECURSIVE FETCHER (ThreadPoolExecutor for speed)
# ============================================================
def fetch_single_number(mobile):
    """Fetch a single number from API. Returns entry dict or None."""
    try:
        resp = requests.get(API_URL, params={"key": API_KEY, "mobile": mobile}, timeout=8)
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, list) and len(data) > 0:
                return data[0]  # Return first entry
        return None
    except Exception as e:
        logger.error(f"API error for {mobile}: {e}")
        return None

def fetch_all_numbers_fast(start_number, max_depth=MAX_ALT_DEPTH):
    """
    Multi-threaded recursive fetcher.
    Returns list of all unique entries found.
    """
    processed_numbers = set()
    all_entries = []
    numbers_to_fetch = [start_number]
    current_depth = 0
    
    while numbers_to_fetch and current_depth <= max_depth:
        # Filter out already processed
        batch = [n for n in numbers_to_fetch if n not in processed_numbers]
        if not batch:
            break
            
        for n in batch:
            processed_numbers.add(n)
        
        # Fetch all numbers in this batch concurrently
        new_alternates = []
        with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(batch))) as executor:
            future_to_num = {executor.submit(fetch_single_number, num): num for num in batch}
            for future in as_completed(future_to_num):
                num = future_to_num[future]
                try:
                    entry = future.result()
                    if entry:
                        all_entries.append(entry)
                        # Check for alternate number
                        alt = entry.get("alt", "")
                        if alt and alt != "N/A" and alt != num and alt not in processed_numbers:
                            new_alternates.append(alt)
                except Exception as e:
                    logger.error(f"Error processing {num}: {e}")
        
        # Next depth: fetch alternates found in this batch
        numbers_to_fetch = new_alternates
        current_depth += 1
    
    # Remove duplicates by mobile number (keep first occurrence)
    seen_mobiles = set()
    unique_entries = []
    for entry in all_entries:
        mob = entry.get('mobile', '')
        if mob not in seen_mobiles:
            seen_mobiles.add(mob)
            unique_entries.append(entry)
    
    return unique_entries


# ============================================================
# WELCOME IMAGE
# ============================================================
def create_welcome_image(name, user_id, username, trials_left):
    width, height = 800, 520
    img = Image.new("RGB", (width, height), (5, 5, 15))
    draw = ImageDraw.Draw(img)
    
    for i in range(height):
        r = int(5 + (i / height) * 20)
        g = int(5 + (i / height) * 40)
        b = int(15 + (i / height) * 80)
        draw.line([(0, i), (width, i)], fill=(r, g, b))
    
    draw.rectangle([(0, 0), (width, 3)], fill=(0, 255, 100))
    draw.rectangle([(0, height - 3), (width, height)], fill=(0, 255, 100))
    
    try:
        font_title = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 38)
        font_info = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 22)
        font_small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 18)
    except:
        font_title = font_info = font_small = ImageFont.load_default()
    
    title = "⚡ NUMBER INFO BOT ⚡"
    tw = draw.textbbox((0, 0), title, font=font_title)[2]
    draw.text(((width - tw) / 2, 30), title, fill=(0, 255, 100), font=font_title)
    
    draw.text((50, 110), "👤 USER DETAILS", fill=(0, 255, 100), font=font_info)
    draw.text((70, 145), f"Name: {name[:30]}", fill=(255, 255, 255), font=font_small)
    draw.text((70, 175), f"User ID: {user_id}", fill=(200, 200, 200), font=font_small)
    if username:
        draw.text((70, 205), f"Username: @{username}", fill=(200, 200, 200), font=font_small)
    
    draw.text((width // 2 - 120, 270), f"FREE TRIALS LEFT: {trials_left}", fill=(0, 255, 100), font=font_info)
    
    draw.text((width // 2 - 150, height - 100), "⚠️ DON'T MISUSE — YOU WILL BE BANNED", fill=(255, 50, 50), font=font_small)
    draw.text((width // 2 - 100, height - 60), f"⚡ DEVELOPER: {DEVELOPER}", fill=(0, 255, 100), font=font_small)
    
    bio = BytesIO()
    img.save(bio, format="PNG")
    bio.seek(0)
    return bio


# ============================================================
# PRICE IMAGE
# ============================================================
def create_price_image():
    width, height = 500, 400
    img = Image.new("RGB", (width, height), (5, 5, 15))
    draw = ImageDraw.Draw(img)
    
    try:
        font_title = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 26)
        font_price = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 20)
    except:
        font_title = font_price = ImageFont.load_default()
    
    draw.text((width // 2 - 110, 30), "💰 PRICE LIST 💰", fill=(0, 255, 100), font=font_title)
    draw.text((60, 90), "📱 1 DAY - ₹29", fill=(255, 255, 255), font=font_price)
    draw.text((60, 130), "📱 1 WEEK - ₹59", fill=(255, 255, 255), font=font_price)
    draw.text((60, 170), "📱 1 MONTH - ₹99", fill=(255, 255, 255), font=font_price)
    draw.text((60, 210), "🔥 UNLIMITED - ₹199", fill=(0, 255, 100), font=font_title)
    draw.text((width // 2 - 100, height - 50), f"⚡ {DEVELOPER}", fill=(0, 180, 255), font=font_price)
    
    bio = BytesIO()
    img.save(bio, format="PNG")
    bio.seek(0)
    return bio


# ============================================================
# QR CODE
# ============================================================
def generate_qr(amount):
    upi_string = f"upi://pay?pa={UPI_ID}&pn=HACKER&am={amount}&cu=INR"
    qr = qrcode.make(upi_string)
    bio = BytesIO()
    qr.save(bio, 'PNG')
    bio.seek(0)
    return bio


# ============================================================
# FORMAT OUTPUT - GREEN JSON BOX STYLE
# ============================================================
def escape_html(text):
    """Escape HTML special chars for safe display."""
    if text is None:
        return 'N/A'
    return str(text).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

def format_output_json_box(all_entries, main_number):
    """
    Format output as a green JSON-like code block.
    Uses HTML parse_mode with <pre> tag for monospace green box.
    """
    if not all_entries:
        return "❌ <b>No data found.</b>"
    
    # Build a JSON-like structure
    result_dict = {
        "searched_number": main_number,
        "total_entries": len(all_entries),
        "records": []
    }
    
    for idx, entry in enumerate(all_entries):
        entry_mobile = entry.get('mobile', 'N/A')
        name = entry.get('name', 'N/A')
        fname = entry.get('fname', 'N/A')
        address = entry.get('address', 'N/A').replace("!", ", ")
        alt = entry.get('alt', 'N/A')
        circle = entry.get('circle', 'N/A')
        email = entry.get('email') or 'N/A'
        
        # Aadhaar ID (masked)
        aadhaar = entry.get('id', 'N/A')
        if aadhaar != 'N/A' and len(str(aadhaar)) >= 12:
            aadhaar_display = f"XXXX-XXXX-{str(aadhaar)[-4:]}"
        elif aadhaar != 'N/A':
            aadhaar_display = str(aadhaar)
        else:
            aadhaar_display = 'N/A'
        
        record = {
            "entry": idx + 1,
            "mobile": entry_mobile,
            "name": name,
            "father": fname,
            "address": address[:120],
            "alt_number": alt,
            "circle": circle,
            "email": email,
            "aadhaar_id": aadhaar_display
        }
        result_dict["records"].append(record)
    
    # Pretty print as JSON string
    json_str = json.dumps(result_dict, indent=2, ensure_ascii=False)
    
    # Build the green box message using HTML
    # We use <pre> tag which renders as monospace in Telegram
    # Green color is achieved with emoji indicators and clean formatting
    header = f"<b>📱 SEARCH RESULTS</b>\n"
    header += f"<b>Number:</b> <code>{escape_html(main_number)}</code>\n"
    header += f"<b>Records Found:</b> {len(all_entries)}\n"
    header += "━" * 30 + "\n\n"
    
    # Format each entry in a clean JSON style
    body = ""
    for record in result_dict["records"]:
        body += f"<b>📌 ENTRY #{record['entry']}</b>\n"
        body += f"<pre>"
        body += f"{'  \"mobile\"':15} : \"{escape_html(record['mobile'])}\"\n"
        body += f"{'  \"name\"':15} : \"{escape_html(record['name'])}\"\n"
        body += f"{'  \"father\"':15} : \"{escape_html(record['father'])}\"\n"
        body += f"{'  \"address\"':15} : \"{escape_html(record['address'])}\"\n"
        body += f"{'  \"alt_number\"':15} : \"{escape_html(record['alt_number'])}\"\n"
        body += f"{'  \"circle\"':15} : \"{escape_html(record['circle'])}\"\n"
        body += f"{'  \"email\"':15} : \"{escape_html(record['email'])}\"\n"
        body += f"{'  \"aadhaar_id\"':15} : \"{escape_html(record['aadhaar_id'])}\""
        body += f"</pre>\n"
        body += "━" * 30 + "\n"
    
    footer = f"\n⚡ <b>Developer:</b> {DEVELOPER}"
    
    full_msg = header + body + footer
    
    # If message is too long, split into multiple
    return full_msg


# ============================================================
# BOT HANDLERS
# ============================================================

async def start(update: Update, context):
    user = update.effective_user
    user_id = user.id
    name = user.full_name or user.first_name or "Unknown"
    username = user.username or ""
    
    users = get_users()
    user_key = str(user_id)
    
    # Notify owner
    try:
        await context.bot.send_message(
            chat_id=OWNER_ID,
            text=f"🆕 NEW USER STARTED!\n\nName: {name}\nUser ID: {user_id}\nUsername: @{username if username else 'None'}\nTime: {datetime.now()}\n\n⚡ {DEVELOPER}"
        )
    except:
        pass
    
    if user_key in users and users[user_key].get("started"):
        await update.message.reply_text(
            f"✅ You have already started the bot!\n\n"
            f"Name: {name}\nID: {user_id}\n\n"
            f"Use /trials to check free trials.\n"
            f"Use /price to see price list.\n\n"
            f"⚡ {DEVELOPER}"
        )
        return
    
    if user_key not in users:
        users[user_key] = {
            "name": name,
            "username": username,
            "trials": 2,
            "used_trials": 0,
            "expiry": None,
            "started": True
        }
    else:
        users[user_key]["started"] = True
        if "trials" not in users[user_key]:
            users[user_key]["trials"] = 2
            users[user_key]["used_trials"] = 0
    
    save_users(users)
    
    trials_left = users[user_key].get("trials", 2)
    
    img = create_welcome_image(name, user_id, username, trials_left)
    
    await update.message.reply_photo(
        photo=img,
        caption=f"✅ ACCESS GRANTED!\n\nName: {name}\nID: {user_id}\nUsername: @{username if username else 'None'}\n\n⚠️ DON'T MISUSE — YOU WILL BE BANNED\n\n📱 You have {trials_left} FREE TRIALS!\n\n⚡ {DEVELOPER}"
    )
    
    price_img = create_price_image()
    await update.message.reply_photo(
        photo=price_img,
        caption=f"💰 PRICE LIST\n\n1 DAY - ₹29\n1 WEEK - ₹59\n1 MONTH - ₹99\nUNLIMITED - ₹199\n\nType 29, 59, 99, or 199 to buy.\n\n⚡ {DEVELOPER}"
    )


async def trials_cmd(update: Update, context):
    user_id = update.effective_user.id
    users = get_users()
    user_key = str(user_id)
    
    if user_key not in users:
        await update.message.reply_text("❌ Please use /start first!")
        return
    
    trials_left = users[user_key].get("trials", 0)
    used = users[user_key].get("used_trials", 0)
    
    await update.message.reply_text(
        f"📊 FREE TRIALS\n━━━━━━━━━━━━━━━━━━━━━━\n"
        f"Remaining: {trials_left}\n"
        f"Used: {used}\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Type 29, 59, 99, or 199 to buy a plan.\n\n"
        f"⚡ {DEVELOPER}"
    )


async def price_cmd(update: Update, context):
    price_img = create_price_image()
    await update.message.reply_photo(photo=price_img, caption=f"💰 Price List\n⚡ {DEVELOPER}")


async def handle_number(update: Update, context):
    user_id = update.effective_user.id
    user_key = str(user_id)
    text = update.message.text.strip()
    
    if text in ["29", "59", "99", "199"]:
        await handle_payment(update, context, text)
        return
    
    users = get_users()
    
    if user_key not in users:
        await update.message.reply_text("❌ Please use /start first!")
        return
    
    expiry = users[user_key].get("expiry")
    is_premium = False
    if expiry:
        exp_date = datetime.fromisoformat(expiry)
        if datetime.now() < exp_date:
            is_premium = True
    
    if not is_premium:
        trials_left = users[user_key].get("trials", 0)
        if trials_left <= 0:
            await update.message.reply_text(
                f"❌ FREE TRIALS EXHAUSTED!\n\n"
                f"Select your plan:\n"
                f"Type 29 for 1 DAY\n"
                f"Type 59 for 1 WEEK\n"
                f"Type 99 for 1 MONTH\n"
                f"Type 199 for UNLIMITED\n\n"
                f"⚡ {DEVELOPER}"
            )
            return
    
    # Clean phone number
    mobile = ''.join(filter(str.isdigit, text))
    if len(mobile) == 10:
        mobile = "91" + mobile
    elif len(mobile) < 10:
        await update.message.reply_text("❌ Invalid number! Send 10 digit number.")
        return
    
    status_msg = await update.message.reply_text(
        "🔍 <b>SEARCHING DATABASE...</b>\n"
        "⏳ Fetching main & all alternate numbers...",
        parse_mode=ParseMode.HTML
    )
    
    # Use the fast multi-threaded recursive fetcher
    all_entries = fetch_all_numbers_fast(mobile, max_depth=MAX_ALT_DEPTH)
    
    if not all_entries:
        await status_msg.edit_text(
            f"❌ <b>NO DATA FOUND</b> for <code>{escape_html(mobile)}</code>\n\n"
            f"• Number may not be registered\n"
            f"• Try with Aadhaar registered number\n\n"
            f"⚡ {DEVELOPER}",
            parse_mode=ParseMode.HTML
        )
        return
    
    # Deduct trial if not premium
    if not is_premium:
        users[user_key]["trials"] = users[user_key].get("trials", 2) - 1
        users[user_key]["used_trials"] = users[user_key].get("used_trials", 0) + 1
        save_users(users)
        new_trials = users[user_key]["trials"]
    
    # Format as JSON green box
    output = format_output_json_box(all_entries, mobile)
    
    # Send output in green HTML formatted message
    if not is_premium:
        trial_msg = (
            f"\n\n⚠️ <b>Trial used!</b> "
            f"Remaining: {new_trials} ✨"
            f"\n⚡ <b>Developer:</b> {DEVELOPER}"
        )
        output += trial_msg
    
    # Delete status message and send final result
    await status_msg.delete()
    
    # If output is very long, split into chunks
    if len(output) > 4000:
        parts = []
        current = ""
        for line in output.split('\n'):
            if len(current) + len(line) + 1 > 3900:
                parts.append(current)
                current = line
            else:
                current += "\n" + line if current else line
        if current:
            parts.append(current)
        
        for part in parts:
            await update.message.reply_text(part, parse_mode=ParseMode.HTML)
    else:
        await update.message.reply_text(output, parse_mode=ParseMode.HTML)


async def handle_payment(update: Update, context, amount):
    user_id = update.effective_user.id
    name = update.effective_user.full_name or update.effective_user.first_name
    
    plan_days = {"29": 1, "59": 7, "99": 30, "199": 3650}
    days = plan_days.get(amount, 0)
    
    qr = generate_qr(amount)
    
    await update.message.reply_photo(
        photo=qr,
        caption=f"💰 PAYMENT REQUEST\n━━━━━━━━━━━━━━━━━━━━━━\n"
                f"Plan: {days} days\n"
                f"Amount: ₹{amount}\n"
                f"UPI: {UPI_ID}\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"SEND SCREENSHOT AFTER PAYMENT\n"
                f"Contact: {DEVELOPER}\n\n"
                f"⚡ {DEVELOPER}"
    )
    
    context.user_data["pending_amount"] = amount
    context.user_data["pending_days"] = days


async def photo_handler(update: Update, context):
    user_id = update.effective_user.id
    name = update.effective_user.full_name or update.effective_user.first_name
    username = update.effective_user.username or ""
    
    if "pending_amount" not in context.user_data:
        await update.message.reply_text("❌ No pending payment. Use /start first.")
        return
    
    amount = context.user_data["pending_amount"]
    days = context.user_data["pending_days"]
    
    pending = get_pending()
    pending[str(user_id)] = {
        "amount": amount,
        "days": days,
        "name": name,
        "username": username,
        "timestamp": datetime.now().isoformat()
    }
    save_pending(pending)
    
    photo = await update.message.photo[-1].get_file()
    img = await photo.download_as_bytearray()
    
    await update.message.reply_text(
        f"⏳ WAITING FOR APPROVAL...\n\n"
        f"Plan: {days} days\n"
        f"Amount: ₹{amount}\n\n"
        f"Contact: {DEVELOPER}\n\n"
        f"⚡ {DEVELOPER}"
    )
    
    await update.application.bot.send_photo(
        chat_id=OWNER_ID,
        photo=img,
        caption=f"💳 PAYMENT RECEIVED!\n━━━━━━━━━━━━━━━━━━━━━━\n"
                f"Name: {name}\n"
                f"User ID: {user_id}\n"
                f"Username: @{username}\n"
                f"Amount: ₹{amount}\n"
                f"Days: {days}\n"
                f"Time: {datetime.now()}\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"To approve: /approve {user_id} {days}\n"
                f"To reject: /reject {user_id}\n\n"
                f"⚡ {DEVELOPER}"
    )
    
    del context.user_data["pending_amount"]
    del context.user_data["pending_days"]


async def approve_cmd(update: Update, context):
    if update.effective_user.id != OWNER_ID:
        await update.message.reply_text("❌ Only owner can use this!")
        return
    
    if len(context.args) < 2:
        await update.message.reply_text("Usage: /approve USER_ID DAYS")
        return
    
    target_id = context.args[0]
    days = int(context.args[1])
    
    users = get_users()
    if target_id not in users:
        users[target_id] = {}
    
    expiry = (datetime.now() + timedelta(days=days)).isoformat()
    users[target_id]["expiry"] = expiry
    users[target_id]["trials"] = 0
    save_users(users)
    
    pending = get_pending()
    if target_id in pending:
        del pending[target_id]
        save_pending(pending)
    
    await update.message.reply_text(f"✅ User {target_id} approved for {days} days!")
    
    try:
        await update.application.bot.send_message(
            chat_id=int(target_id),
            text=f"✅ PAYMENT APPROVED!\n━━━━━━━━━━━━━━━━━━━━━━\n"
                 f"Your plan has been activated!\n"
                 f"Access: {days} days\n"
                 f"Expires: {(datetime.now() + timedelta(days=days)).strftime('%Y-%m-%d')}\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
                 f"Send any number to get details!\n\n"
                 f"⚡ {DEVELOPER}"
        )
    except:
        pass


async def reject_cmd(update: Update, context):
    if update.effective_user.id != OWNER_ID:
        await update.message.reply_text("❌ Only owner can use this!")
        return
    
    if len(context.args) < 1:
        await update.message.reply_text("Usage: /reject USER_ID")
        return
    
    target_id = context.args[0]
    
    pending = get_pending()
    if target_id in pending:
        del pending[target_id]
        save_pending(pending)
    
    await update.message.reply_text(f"❌ User {target_id} payment rejected!")
    
    try:
        await update.application.bot.send_message(
            chat_id=int(target_id),
            text=f"❌ PAYMENT REJECTED!\n━━━━━━━━━━━━━━━━━━━━━━\n"
                 f"Your payment could not be verified.\n"
                 f"Please contact {DEVELOPER} for support.\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
                 f"⚡ {DEVELOPER}"
        )
    except:
        pass


async def remove_cmd(update: Update, context):
    if update.effective_user.id != OWNER_ID:
        await update.message.reply_text("❌ Only owner can use this!")
        return
    
    if len(context.args) < 1:
        await update.message.reply_text("Usage: /remove USER_ID")
        return
    
    target_id = context.args[0]
    
    users = get_users()
    if target_id in users:
        del users[target_id]
        save_users(users)
    
    await update.message.reply_text(f"❌ User {target_id} removed!")


async def broadcast_cmd(update: Update, context):
    if update.effective_user.id != OWNER_ID:
        await update.message.reply_text("❌ Only owner can use this!")
        return
    
    if len(context.args) < 1:
        await update.message.reply_text("Usage: /broadcast MESSAGE")
        return
    
    msg = ' '.join(context.args)
    users = get_users()
    sent = 0
    
    for uid in users.keys():
        try:
            await update.application.bot.send_message(
                chat_id=int(uid), 
                text=f"📢 BROADCAST\n━━━━━━━━━━━━━━━━━━━━━━\n{msg}\n━━━━━━━━━━━━━━━━━━━━━━\n\n⚡ {DEVELOPER}"
            )
            sent += 1
        except:
            pass
    
    await update.message.reply_text(f"✅ Broadcast sent to {sent} users!")


async def users_cmd(update: Update, context):
    if update.effective_user.id != OWNER_ID:
        await update.message.reply_text("❌ Only owner can use this!")
        return
    
    users = get_users()
    pending = get_pending()
    
    msg = f"👥 USERS STATS\n━━━━━━━━━━━━━━━━━━━━━━\n"
    msg += f"Total Users: {len(users)}\n"
    msg += f"Pending Payments: {len(pending)}\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    msg += f"Pending Users:\n"
    for uid, data in pending.items():
        msg += f"• {uid} - ₹{data.get('amount', '?')} - {data.get('name', '?')}\n"
    
    await update.message.reply_text(msg)


async def help_cmd(update: Update, context):
    await update.message.reply_text(
        f"🤖 NUMBER INFO BOT - HELP\n━━━━━━━━━━━━━━━━━━━━━━\n"
        f"/start - Start the bot\n"
        f"/trials - Check free trials\n"
        f"/price - View price list\n"
        f"/help - Show this help\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Send any phone number to get details!\n\n"
        f"⚡ {DEVELOPER}"
    )


# ============================================================
# FLASK
# ============================================================
@flask_app.route("/")
def home():
    return "✅ NUMBER INFO BOT IS RUNNING!"

def run_flask():
    flask_app.run(host="0.0.0.0", port=PORT, debug=False, use_reloader=False)


# ============================================================
# MAIN
# ============================================================
if __name__ == "__main__":
    threading.Thread(target=run_flask, daemon=True).start()
    
    application = Application.builder().token(BOT_TOKEN).build()
    
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("trials", trials_cmd))
    application.add_handler(CommandHandler("price", price_cmd))
    application.add_handler(CommandHandler("help", help_cmd))
    application.add_handler(CommandHandler("approve", approve_cmd))
    application.add_handler(CommandHandler("reject", reject_cmd))
    application.add_handler(CommandHandler("remove", remove_cmd))
    application.add_handler(CommandHandler("broadcast", broadcast_cmd))
    application.add_handler(CommandHandler("users", users_cmd))
    application.add_handler(MessageHandler(filters.PHOTO, photo_handler))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_number))
    
    print("🚀 NUMBER INFO BOT STARTED!")
    print(f"👑 Owner: {OWNER_USERNAME}")
    print(f"📱 Max Alt Depth: {MAX_ALT_DEPTH}")
    print(f"⚡ Workers: {MAX_WORKERS}")
    
    application.run_polling(drop_pending_updates=True)
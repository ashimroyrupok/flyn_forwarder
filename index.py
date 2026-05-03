import requests
import re
import time
import logging
from datetime import datetime

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

BASE = "https://imssms.org"

# আপনার তথ্য এখানে দিন
USERNAME = "hannjembut22"
PASSWORD = "hannjembut22"

BOT_TOKEN = "8244242845:AAERhIGheO0iWKcOS7kuHzS_zzPjEuCljls"
CHAT_ID = -1002712599201

# লিংকের জন্য ভেরিয়েবল
CHANNEL_URL = "https://t.me/dynamo_otp" # আপনার চ্যানেল লিংক
BOT_URL = "https://t.me/dynamo_otp_bot"         # আপনার বট লিংক

session = requests.Session()

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Mobile Safari/537.36",
    "Accept-Language": "en-BD,en;q=0.9",
    "Connection": "keep-alive"
}

AJAX_HEADERS = {
    "User-Agent": HEADERS["User-Agent"],
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": f"{BASE}/client/SMSCDRStats"
}

SENT = set()
sesskey = None

def solve_captcha(html):
    m = re.search(r'(\d+)\s*([\+\-\*xX])\s*(\d+)', html)
    if not m:
        return None
    a = int(m.group(1))
    op = m.group(2)
    b = int(m.group(3))
    if op == "+": return str(a + b)
    if op == "-": return str(a - b)
    return str(a * b)

def login():
    logging.info("Login starting...")
    try:
        r = session.get(BASE + "/login", headers=HEADERS, timeout=20)
        html = r.text
        captcha = solve_captcha(html)
        if not captcha:
            logging.error("Captcha detect failed")
            return False
        token = re.search(r'name=["\']etkk["\']\s*value=["\']([^"\']+)["\']', html)
        if not token:
            logging.error("etkk token not found")
            return False
        etkk = token.group(1)
        logging.info(f"Captcha solved -> {captcha} | etkk -> {etkk}")
        payload = {
            "etkk": etkk,
            "username": USERNAME,
            "password": PASSWORD,
            "capt": captcha
        }
        r = session.post(BASE + "/signin", headers=HEADERS, data=payload, allow_redirects=True, timeout=20)
        if "PHPSESSID" in session.cookies:
            logging.info("Login success")
            return True
        logging.error("Login failed")
        return False
    except Exception as e:
        logging.error(f"Login Exception: {e}")
        return False

def get_sesskey():
    logging.info("Fetching sesskey...")
    try:
        r = session.get(BASE + "/client/SMSCDRStats", headers=HEADERS, timeout=20)
        m = re.search(r'sesskey=([A-Za-z0-9=]+)', r.text)
        if m:
            key = m.group(1)
            logging.info(f"sesskey -> {key}")
            return key
        logging.error("sesskey not found")
        return None
    except: return None

def send_telegram(text):
    try:
        # চ্যানেল এবং বটের জন্য ইনলাইন বাটন যোগ করা হয়েছে
        reply_markup = {
            "inline_keyboard": [[
                {"text": "📢 Channel", "url": CHANNEL_URL},
                {"text": "🤖 Number Bot", "url": BOT_URL}
            ]]
        }
        requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={
                "chat_id": CHAT_ID,
                "text": text,
                "parse_mode": "HTML",
                "reply_markup": reply_markup
            },
            timeout=10
        )
    except Exception as e:
        logging.error(f"Telegram Send Error: {e}")

def fetch():
    global sesskey
    today = datetime.now().strftime("%Y-%m-%d")
    params = {
        "fdate1": f"{today} 00:00:00",
        "fdate2": f"{today} 23:59:59",
        "fg": "0",
        "sesskey": sesskey,
        "sEcho": "1",
        "iDisplayLength": "25",
        "_": str(int(time.time()*1000))
    }
    try:
        r = session.get(BASE + "/client/res/data_smscdr.php", headers=AJAX_HEADERS, params=params, timeout=20)
        if "aaData" not in r.text: return None
        return r.json()
    except: return None

def monitor():
    global sesskey
    logging.info("OTP monitor started")
    while True:
        data = fetch()
        if not data:
            logging.warning("session expired -> relogin")
            if not login():
                time.sleep(10)
                continue
            sesskey = get_sesskey()
            time.sleep(3)
            continue

        rows = data.get("aaData", [])
        for r in rows:
            if len(r) < 5: continue
            
            raw_number = str(r[2])
            service = r[3]
            message = r[4]

            uid = raw_number + message[:15]
            if uid in SENT: continue

            # --- ১. নাম্বার মাস্কিং (প্রথম ৩টি এবং শেষ ৪টি থাকবে) ---
            if len(raw_number) > 7:
                masked_number = f"{raw_number[:3]}***{raw_number[-4:]}"
            else:
                masked_number = raw_number # নাম্বার ছোট হলে মাস্কিং করবে না

            # --- ২. অ্যাডভান্সড OTP ডিটেক্ট (regex) ---
            # এটি ৪-৮ ডিজিটের কোড অথবা ১২৩-৪৫৬ ফরম্যাট ধরবে
            otp_match = re.search(r'\b\d{4,8}\b|\b\d{3}-\d{3}\b', message)
            otp = otp_match.group(0) if otp_match else "N/A"

            text = f"""
📍 <b>New OTP Received</b>
📱 <b>Service:</b> {service}
📞 <b>Number:</b> <code>{masked_number}</code>
🔑 <b>OTP:</b> <code>{otp}</code>

💬 <b>Message:</b>
<i>{message}</i>
"""
            send_telegram(text)
            SENT.add(uid)
            logging.info(f"Forwarded OTP -> {masked_number}")

        if len(SENT) > 1000: SENT.clear() # মেমোরি ক্লিনিং
        time.sleep(10)

if __name__ == "__main__":
    if login():
        sesskey = get_sesskey()
        if sesskey:
            monitor()

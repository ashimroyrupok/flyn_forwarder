#!/usr/bin/env python3
"""
DYNAMO-Wolf OTP Monitor - Production Grade SMS Forwarder
Author: DYNAMO-Wolf
Version: 2.0.0
Description: Monitors SMS messages from IMS panel and forwards OTPs to Telegram
"""

import os
import sys
import json
import signal
import requests
import time
import re
import logging
from logging.handlers import RotatingFileHandler
from datetime import datetime
from typing import Optional, Dict, List, Tuple, Set
from dataclasses import dataclass
from enum import Enum
from dotenv import load_dotenv
from countries import COUNTRY_PREFIX

# ============================================================================
# Configuration Classes
# ============================================================================

@dataclass
class APIConfig:
    """API configuration settings"""
    base_url: str
    username: str
    password: str
    login_page: str
    signin_url: str
    report_page: str
    api_url: str
    
@dataclass
class TelegramConfig:
    """Telegram configuration settings"""
    bot_token: str
    chat_id: str
    channel_url: str
    bot_url: str

@dataclass
class MonitorConfig:
    """Monitor configuration settings"""
    name: str
    fetch_interval: int = 8
    max_retries: int = 5
    retry_delay: int = 5
    max_sent_ids: int = 2000
    request_timeout: int = 30
    session_cleanup_interval: int = 3600  # 1 hour

class LogLevel(Enum):
    """Log levels for different environments"""
    DEBUG = logging.DEBUG
    INFO = logging.INFO
    WARNING = logging.WARNING
    ERROR = logging.ERROR
    CRITICAL = logging.CRITICAL

# ============================================================================
# Logging Setup
# ============================================================================

def setup_logging(log_level: LogLevel = LogLevel.INFO, log_file: str = "otp_monitor.log"):
    """
    Setup professional logging with rotation and file/console output
    
    Args:
        log_level: Logging level (default: INFO)
        log_file: Path to log file
    """
    # Create formatter
    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(filename)s:%(lineno)d - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    
    # Console handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    console_handler.setLevel(log_level.value)
    
    # File handler with rotation (10 MB per file, keep 5 backups)
    file_handler = RotatingFileHandler(
        log_file, 
        maxBytes=10*1024*1024,  # 10 MB
        backupCount=5
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(log_level.value)
    
    # Get root logger
    logger = logging.getLogger(__name__)
    logger.setLevel(log_level.value)
    logger.addHandler(console_handler)
    logger.addHandler(file_handler)
    
    return logger

# Initialize logger
logger = setup_logging(LogLevel.INFO)

# ============================================================================
# Environment Configuration
# ============================================================================

class ConfigManager:
    """Manages application configuration from environment variables"""
    
    def __init__(self):
        load_dotenv()
        self.validate_config()
    
    def validate_config(self):
        """Validate required environment variables"""
        required_vars = ['BOT_TOKEN', 'CHAT_ID']
        missing_vars = [var for var in required_vars if not os.getenv(var)]
        
        if missing_vars:
            raise ValueError(f"Missing required environment variables: {', '.join(missing_vars)}")
    
    @property
    def bot_token(self) -> str:
        return os.getenv('BOT_TOKEN')
    
    @property
    def chat_id(self) -> str:
        return os.getenv('CHAT_ID')
    
    @property
    def api_config(self) -> APIConfig:
        return APIConfig(
            base_url="http://91.232.105.47/ints",
            username="Ashim123",
            password="Ashim123",
            login_page="http://91.232.105.47/ints/login",
            signin_url="http://91.232.105.47/ints/signin",
            report_page="http://91.232.105.47/ints/client/SMSCDRStats",
            api_url="http://91.232.105.47/ints/client/res/data_smscdr.php"
        )
    
    @property
    def telegram_config(self) -> TelegramConfig:
        return TelegramConfig(
            bot_token=self.bot_token,
            chat_id=self.chat_id,
            channel_url="https://t.me/dynamo_otp",
            bot_url="https://t.me/dynamo_otp_bot"
        )
    
    @property
    def monitor_config(self) -> MonitorConfig:
        return MonitorConfig(name="DYNAMO-Wolf")

# ============================================================================
# Captcha Solver
# ============================================================================

class CaptchaSolver:
    """Handles captcha extraction and solving"""
    
    PATTERNS = [
        r'(\d+)\s*([+\-*xX])\s*(\d+)',
        r'(\d+)\s*([+\-*xX])\s*(\d+)\s*=',
        r'<span[^>]*>(\d+)\s*([+\-*xX])\s*(\d+)</span>',
    ]
    
    @classmethod
    def solve(cls, html: str) -> Optional[str]:
        """
        Solve captcha from HTML
        
        Args:
            html: HTML content containing captcha
            
        Returns:
            Solved captcha as string or None if not found
        """
        for pattern in cls.PATTERNS:
            match = re.search(pattern, html)
            if match:
                try:
                    a = int(match.group(1))
                    op = match.group(2)
                    b = int(match.group(3))
                    
                    if op == '+':
                        result = a + b
                    elif op == '-':
                        result = a - b
                    elif op in ['*', 'x', 'X']:
                        result = a * b
                    else:
                        logger.warning(f"Unknown operator: {op}")
                        continue
                    
                    logger.debug(f"Captcha solved: {a} {op} {b} = {result}")
                    return str(result)
                    
                except (ValueError, IndexError) as e:
                    logger.error(f"Error solving captcha: {e}")
                    continue
        
        logger.debug(f"No captcha pattern found in HTML: {html[:200]}")
        return None

# ============================================================================
# OTP Extractor
# ============================================================================

class OTPExtractor:
    """Extracts OTP codes from messages"""
    
    PATTERNS = [
        (r'\b\d{4,8}\b', None),  # Standalone 4-8 digits
        (r'\b\d{3}\s\d{3}\b', None),  # 3 digits space 3 digits
        (r'OTP:?\s*(\d{4,8})', 1),  # OTP: 123456
        (r'code:?\s*(\d{4,8})', 1),  # code: 123456
        (r'verification\s+code:?\s*(\d{4,8})', 1),  # verification code: 123456
        (r'(\d{6})', 1),  # Generic 6-digit code
    ]
    
    @classmethod
    def extract(cls, text: str) -> Optional[str]:
        """
        Extract OTP from message text
        
        Args:
            text: Message content
            
        Returns:
            Extracted OTP or None
        """
        if not text:
            return None
        
        text_str = str(text)
        
        for pattern, group_index in cls.PATTERNS:
            match = re.search(pattern, text_str, re.IGNORECASE)
            if match:
                if group_index:
                    otp = match.group(group_index) if match.groups() else match.group(0)
                else:
                    otp = match.group(0)
                
                otp = otp.replace(" ", "")
                if len(otp) >= 4:
                    logger.debug(f"OTP extracted: {otp} from pattern: {pattern}")
                    return otp
        
        return None

# ============================================================================
# Country Flag Helper
# ============================================================================

class CountryHelper:
    """Helper class for country-specific operations"""
    
    @staticmethod
    def get_flag(phone_number: str) -> str:
        """
        Get flag emoji for phone number
        
        Args:
            phone_number: Phone number string
            
        Returns:
            Flag emoji or 🌍 as default
        """
        if not phone_number:
            return "🌍"
        
        num_str = str(phone_number)
        for prefix, flag in COUNTRY_PREFIX.items():
            if num_str.startswith(str(prefix)):
                return flag
        
        return "🌍"
    
    @staticmethod
    def mask_number(phone_number: str) -> str:
        """
        Mask phone number for privacy
        
        Args:
            phone_number: Phone number to mask
            
        Returns:
            Masked phone number
        """
        num_str = str(phone_number)
        if len(num_str) > 7:
            return f"{num_str[:5]}***{num_str[-4:]}"
        elif len(num_str) > 4:
            return f"{num_str[:2]}***{num_str[-2:]}"
        else:
            return "***"

# ============================================================================
# Telegram Notifier
# ============================================================================

class TelegramNotifier:
    """Handles Telegram message sending"""
    
    def __init__(self, config: TelegramConfig):
        self.config = config
        self.base_url = f"https://api.telegram.org/bot{config.bot_token}"
    
    def send_otp(self, phone_number: str, service: str, message: str) -> bool:
        """
        Send OTP notification to Telegram
        
        Args:
            phone_number: Phone number that received SMS
            service: Service name
            message: SMS message content
            
        Returns:
            True if sent successfully, False otherwise
        """
        try:
            otp = OTPExtractor.extract(message)
            flag = CountryHelper.get_flag(phone_number)
            masked_number = CountryHelper.mask_number(phone_number)
            
            # Truncate message if too long
            if len(message) > 200:
                message = message[:197] + "..."
            
            # Build message
            if otp:
                caption = (
                    f"📍 <b>Country:</b> {flag}\n"
                    f"📱 <b>Service:</b> {service.upper()}\n"
                    f"📞 <b>Number:</b> <code>{masked_number}</code>\n"
                    f"🔑 <b>OTP:</b> <code>{otp}</code>\n\n"
                    f"💬 <b>Message:</b>\n{message}"
                )
            else:
                caption = (
                    f"📍 <b>Country:</b> {flag}\n"
                    f"📱 <b>Service:</b> {service.upper()}\n"
                    f"📞 <b>Number:</b> <code>{masked_number}</code>\n"
                    f"🔑 <b>OTP:</b> N/A\n\n"
                    f"💬 <b>Message:</b>\n{message}"
                )
            
            # Keyboard markup
            keyboard = {
                "inline_keyboard": [[
                    {"text": "📢 Channel", "url": self.config.channel_url},
                    {"text": "🤖 Number Bot", "url": self.config.bot_url}
                ]]
            }
            
            # Send message
            response = requests.post(
                f"{self.base_url}/sendMessage",
                json={
                    "chat_id": self.config.chat_id,
                    "text": caption,
                    "parse_mode": "HTML",
                    "reply_markup": keyboard
                },
                timeout=15
            )
            
            if response.status_code == 200:
                logger.info(f"✅ OTP sent for {masked_number} - Service: {service}")
                return True
            else:
                logger.error(f"Telegram API error: {response.status_code} - {response.text}")
                return False
                
        except requests.exceptions.RequestException as e:
            logger.error(f"Telegram request error: {e}")
            return False
        except Exception as e:
            logger.error(f"Unexpected error sending to Telegram: {e}", exc_info=True)
            return False

# ============================================================================
# IMS API Client
# ============================================================================

class IMSClient:
    """Client for interacting with IMS API"""
    
    def __init__(self, api_config: APIConfig):
        self.config = api_config
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Mobile Safari/537.36",
            "Accept-Language": "en-BD,en;q=0.9",
            "Accept-Encoding": "gzip, deflate",
            "Connection": "keep-alive"
        })
    
    def login(self) -> bool:
        """
        Authenticate with IMS panel
        
        Returns:
            True if login successful, False otherwise
        """
        try:
            logger.info("Attempting login to IMS panel...")
            
            # Clear any existing cookies
            self.session.cookies.clear()
            
            # Get login page
            response = self.session.get(
                self.config.login_page,
                timeout=self.config.request_timeout if hasattr(self.config, 'request_timeout') else 30
            )
            response.raise_for_status()
            
            # Solve captcha
            captcha = CaptchaSolver.solve(response.text)
            if not captcha:
                logger.error("Failed to solve captcha")
                return False
            
            logger.info(f"Captcha solved: {captcha}")
            
            # Prepare login payload
            payload = {
                "username": self.config.username,
                "password": self.config.password,
                "capt": captcha
            }
            
            # Post login
            login_headers = {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "http://91.232.105.47",
                "Referer": self.config.login_page,
                "Upgrade-Insecure-Requests": "1"
            }
            
            response = self.session.post(
                self.config.signin_url,
                data=payload,
                headers=login_headers,
                timeout=30,
                allow_redirects=True
            )
            
            # Verify login success
            if "PHPSESSID" in self.session.cookies:
                logger.info("✅ Login successful")
                return True
            else:
                logger.error("Login failed - no session cookie received")
                return False
                
        except requests.exceptions.RequestException as e:
            logger.error(f"Login request error: {e}")
            return False
        except Exception as e:
            logger.error(f"Unexpected login error: {e}", exc_info=True)
            return False
    
    def fetch_records(self) -> Optional[List[Tuple]]:
        """
        Fetch SMS records from IMS panel
        
        Returns:
            List of records or None if failed
        """
        if "PHPSESSID" not in self.session.cookies:
            logger.warning("No active session, login required")
            return None
        
        today = datetime.now().strftime("%Y-%m-%d")
        
        # DataTables parameters
        params = {
            "fdate1": f"{today} 00:00:00",
            "fdate2": f"{today} 23:59:59",
            "frange": "", "fnum": "", "fcli": "",
            "fgdate": "", "fgmonth": "", "fgrange": "",
            "fgnumber": "", "fgcli": "", "fg": "0",
            "sEcho": "1", "iColumns": "7",
            "sColumns": ",,,,,,", "iDisplayStart": "0",
            "iDisplayLength": "25",
            "mDataProp_0": "0", "sSearch_0": "", "bRegex_0": "false",
            "bSearchable_0": "true", "bSortable_0": "true",
            "mDataProp_1": "1", "sSearch_1": "", "bRegex_1": "false",
            "bSearchable_1": "true", "bSortable_1": "true",
            "mDataProp_2": "2", "sSearch_2": "", "bRegex_2": "false",
            "bSearchable_2": "true", "bSortable_2": "true",
            "mDataProp_3": "3", "sSearch_3": "", "bRegex_3": "false",
            "bSearchable_3": "true", "bSortable_3": "true",
            "mDataProp_4": "4", "sSearch_4": "", "bRegex_4": "false",
            "bSearchable_4": "true", "bSortable_4": "true",
            "mDataProp_5": "5", "sSearch_5": "", "bRegex_5": "false",
            "bSearchable_5": "true", "bSortable_5": "true",
            "mDataProp_6": "6", "sSearch_6": "", "bRegex_6": "false",
            "bSearchable_6": "true", "bSortable_6": "true",
            "sSearch": "", "bRegex": "false",
            "iSortCol_0": "0", "sSortDir_0": "desc",
            "iSortingCols": "1",
            "_": str(int(time.time() * 1000))
        }
        
        headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Referer": self.config.report_page
        }
        
        try:
            response = self.session.get(
                self.config.api_url,
                params=params,
                headers=headers,
                timeout=30
            )
            
            if response.status_code == 200:
                if response.text.strip().startswith('{'):
                    data = response.json()
                    records = data.get("aaData", [])
                    logger.debug(f"Fetched {len(records)} records")
                    return records
                else:
                    logger.warning("Non-JSON response received")
                    return None
            else:
                logger.warning(f"Fetch failed with status: {response.status_code}")
                return None
                
        except requests.exceptions.RequestException as e:
            logger.error(f"Fetch request error: {e}")
            return None
        except json.JSONDecodeError as e:
            logger.error(f"JSON decode error: {e}")
            return None
    
    def is_session_valid(self) -> bool:
        """Check if current session is still valid"""
        return "PHPSESSID" in self.session.cookies

# ============================================================================
# OTP Monitor (Main Application)
# ============================================================================

class OTPMonitor:
    """Main OTP monitoring application"""
    
    def __init__(self, config_manager: ConfigManager):
        self.config = config_manager
        self.ims_client = IMSClient(config_manager.api_config)
        self.telegram = TelegramNotifier(config_manager.telegram_config)
        self.sent_ids: Set[str] = set()
        self.is_running = True
        self.last_cleanup = time.time()
        
        # Register signal handlers
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
    
    def _signal_handler(self, signum, frame):
        """Handle shutdown signals gracefully"""
        logger.info(f"Received signal {signum}, shutting down...")
        self.is_running = False
    
    def _cleanup_old_ids(self):
        """Clean up old sent IDs to prevent memory bloat"""
        current_time = time.time()
        if current_time - self.last_cleanup > 3600:  # Every hour
            if len(self.sent_ids) > self.config.monitor_config.max_sent_ids:
                self.sent_ids.clear()
                logger.info("Cleared sent IDs cache")
            self.last_cleanup = current_time
    
    def _process_record(self, record: List) -> bool:
        """
        Process a single SMS record
        
        Args:
            record: SMS record data
            
        Returns:
            True if processed successfully, False otherwise
        """
        if len(record) < 5:
            return False
        
        # Extract data
        phone_number = str(record[2])
        service = str(record[3])
        message = str(record[4])
        
        # Skip invalid entries
        if phone_number == "0" or not phone_number:
            return False
        
        # Create unique ID
        uid = f"{phone_number}_{message[:20]}"
        
        # Check if already processed
        if uid in self.sent_ids:
            logger.debug(f"Duplicate message for {phone_number}, skipping")
            return False
        
        # Process new OTP
        logger.info(f"New OTP from {phone_number} - Service: {service}")
        
        if self.telegram.send_otp(phone_number, service, message):
            self.sent_ids.add(uid)
            return True
        else:
            logger.warning(f"Failed to send OTP for {phone_number}")
            return False
    
    def run(self):
        """Main monitoring loop"""
        logger.info(f"🚀 Starting {self.config.monitor_config.name} OTP Monitor")
        logger.info(f"📍 Target: {self.config.api_config.base_url}")
        logger.info(f"👤 User: {self.config.api_config.username}")
        
        session_active = False
        retry_count = 0
        consecutive_errors = 0
        
        while self.is_running:
            try:
                # Session management
                if not session_active or not self.ims_client.is_session_valid():
                    logger.info("Establishing session...")
                    if self.ims_client.login():
                        session_active = True
                        retry_count = 0
                        consecutive_errors = 0
                        time.sleep(3)  # Wait after successful login
                    else:
                        retry_count += 1
                        wait_time = min(30, retry_count * self.config.monitor_config.retry_delay)
                        logger.warning(f"Login failed ({retry_count}/{self.config.monitor_config.max_retries}), waiting {wait_time}s")
                        
                        if retry_count >= self.config.monitor_config.max_retries:
                            logger.error("Max retries reached, exiting...")
                            break
                        
                        time.sleep(wait_time)
                        continue
                
                # Fetch and process records
                records = self.ims_client.fetch_records()
                
                if records is not None:
                    consecutive_errors = 0
                    processed_count = 0
                    
                    for record in records:
                        if self._process_record(record):
                            processed_count += 1
                    
                    if processed_count > 0:
                        logger.info(f"Successfully processed {processed_count} new OTPs")
                    
                    # Cleanup old IDs
                    self._cleanup_old_ids()
                else:
                    consecutive_errors += 1
                    logger.warning(f"Failed to fetch records ({consecutive_errors} consecutive errors)")
                    
                    if consecutive_errors >= 3:
                        logger.warning("Multiple fetch failures, re-authenticating...")
                        session_active = False
                        consecutive_errors = 0
                
                # Wait before next iteration
                time.sleep(self.config.monitor_config.fetch_interval)
                
            except Exception as e:
                logger.error(f"Unexpected error in main loop: {e}", exc_info=True)
                time.sleep(10)
        
        logger.info("OTP Monitor stopped")
    
    def status(self) -> Dict:
        """Get current monitor status"""
        return {
            "running": self.is_running,
            "session_active": self.ims_client.is_session_valid(),
            "sent_ids_count": len(self.sent_ids),
            "last_cleanup": datetime.fromtimestamp(self.last_cleanup).isoformat()
        }

# ============================================================================
# Main Entry Point
# ============================================================================

def main():
    """Main entry point for the application"""
    try:
        # Load configuration
        config_manager = ConfigManager()
        
        # Create and run monitor
        monitor = OTPMonitor(config_manager)
        monitor.run()
        
    except ValueError as e:
        logger.error(f"Configuration error: {e}")
        sys.exit(1)
    except KeyboardInterrupt:
        logger.info("Received keyboard interrupt, exiting...")
        sys.exit(0)
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        sys.exit(1)

if __name__ == "__main__":
    main()

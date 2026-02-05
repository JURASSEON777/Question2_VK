#!/usr/bin/env python3

import os
import sys
import re
import time
from pathlib import Path
from datetime import datetime, timedelta
import threading
from typing import Optional, Dict, Any
import logging

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s: %(message)s'
)
logger = logging.getLogger(__name__)


class SteamDownloadMonitor:

    DOWNLOAD_SPEED_PATTERN = re.compile(
        r'Downloading.*?(\d+(?:\.\d+)?)\s*(MB/s|KB/s)'
    )
    APP_ID_PATTERN = re.compile(r'appid\s*(\d+)', re.IGNORECASE)
    DOWNLOAD_STATUS_PATTERN = re.compile(
        r'(Downloading|Paused|Completed|Allocating|Processing)'
    )
    GAME_NAME_PATTERN = re.compile(r'(\d+)\s*:\s*"(.+?)"')

    def __init__(self):
        self.steam_path = self._find_steam_path()
        self.log_file = None
        self.active_download = None
        self.last_position = 0
        self.running = False
        self.app_names = {}
        self._load_app_names()

    def _find_steam_path(self) -> Optional[Path]:
        possible_paths = []

        # Проверяем переменные окружения
        steam_env = os.environ.get('STEAM_PATH')
        if steam_env:
            possible_paths.append(Path(steam_env))

        # Проверяем стандартные пути для разных ОС
        if sys.platform == "win32":
            paths = [
                Path(os.path.expandvars("%ProgramFiles(x86)%")) / "Steam",
                Path(os.path.expandvars("%ProgramFiles%")) / "Steam",
                Path(os.environ.get('LOCALAPPDATA', '')) / "Steam",
            ]
            possible_paths.extend(paths)

        elif sys.platform == "darwin":
            paths = [
                Path.home() / "Library/Application Support/Steam",
                Path("/Applications/Steam.app/Contents/MacOS"),
            ]
            possible_paths.extend(paths)

        else:
            paths = [
                Path.home() / ".steam" / "steam",
                Path.home() / ".local/share/Steam",
                Path("/usr/share/steam"),
            ]
            possible_paths.extend(paths)

        for path in possible_paths:
            if path and path.exists():
                logger.info(f"Найден Steam в: {path}")
                return path

        logger.warning("Steam не найден")
        user_path = input("Введите путь к папке Steam вручную: ").strip()
        if user_path:
            path = Path(user_path)
            if path.exists():
                return path

        raise FileNotFoundError("Не удалось найти папку Steam")

    def _load_app_names(self):
        try:
            # Пробуем найти файлы с названиями игр
            appinfo_files = [
                self.steam_path / "appcache" / "appinfo.vdf",
                self.steam_path / "steamapps" / "appmanifest_*.acf",
            ]

            for pattern in appinfo_files:
                if isinstance(pattern, Path) and pattern.exists():
                    self._parse_appinfo_file(pattern)
                elif isinstance(pattern, str):
                    for file in self.steam_path.glob(pattern):
                        self._parse_appmanifest_file(file)

        except Exception as e:
            logger.warning(f"Не удалось загрузить названия игр: {e}")

    def _parse_appmanifest_file(self, file_path: Path):
        try:
            content = file_path.read_text(encoding='utf-8', errors='ignore')

            appid_match = re.search(r'"appid"\s*"(\d+)"', content)
            name_match = re.search(r'"name"\s*"(.+?)"', content)

            if appid_match and name_match:
                appid = appid_match.group(1)
                name = name_match.group(1)
                self.app_names[appid] = name

        except Exception as e:
            logger.debug(f"Ошибка парсинга {file_path}: {e}")

    def _parse_appinfo_file(self, file_path: Path):
        try:
            content = file_path.read_bytes()
            content_str = content.decode('utf-8', errors='ignore')
            matches = re.findall(r'(\d+).*?"name".*?"(.+?)"', content_str, re.DOTALL)
            for appid, name in matches:
                self.app_names[appid] = name.strip()

        except Exception as e:
            logger.debug(f"Ошибка парсинга: {e}")

    def find_log_file(self) -> Optional[Path]:
        log_files = [
            self.steam_path / "logs" / "content_log.txt",
            self.steam_path / "logs" / "downloading*.txt",
            self.steam_path / "config" / "logs" / "content_log.txt",
        ]

        for log_file in log_files:
            if isinstance(log_file, Path) and log_file.exists():
                return log_file
            elif isinstance(log_file, str):
                for found_file in self.steam_path.glob(log_file):
                    if found_file.exists():
                        return found_file

        log_dir = self.steam_path / "logs"
        if log_dir.exists():
            for file in log_dir.iterdir():
                if "content" in file.name.lower() and file.suffix == ".txt":
                    return file

        return None

    def parse_log_line(self, line: str) -> Dict[str, Any]:
        result = {
            'speed': None,
            'speed_unit': None,
            'app_id': None,
            'game_name': None,
            'status': None,
            'timestamp': datetime.now().strftime('%H:%M:%S')
        }

        try:
            speed_match = self.DOWNLOAD_SPEED_PATTERN.search(line)
            if speed_match:
                result['speed'] = float(speed_match.group(1))
                result['speed_unit'] = speed_match.group(2)

            appid_match = self.APP_ID_PATTERN.search(line)
            if appid_match:
                app_id = appid_match.group(1)
                result['app_id'] = app_id

                if app_id in self.app_names:
                    result['game_name'] = self.app_names[app_id]

                else:
                    name_match = re.search(r'"(.+?)"', line)
                    if name_match:
                        result['game_name'] = name_match.group(1)

            status_match = self.DOWNLOAD_STATUS_PATTERN.search(line)
            if status_match:
                result['status'] = status_match.group(1)

        except Exception as e:
            logger.debug(f"Ошибка парсинга строки логов: {e}")

        return result

    def monitor_downloads(self, duration_minutes: int = 5):
        self.log_file = self.find_log_file()

        if not self.log_file:
            logger.error("Не удалось найти лог файл Steam")
            logger.info("Попробуйте запустить Steam и начать загрузку игры")
            return

        logger.info(f"Мониторинг лог файла: {self.log_file}")
        logger.info(f"Мониторинг будет длиться {duration_minutes} минут")

        self.running = True
        end_time = datetime.now() + timedelta(minutes=duration_minutes)

        log_thread = threading.Thread(target=self._read_logs_continuously)
        log_thread.daemon = True
        log_thread.start()

        try:
            while datetime.now() < end_time and self.running:
                self._print_download_info()
                time.sleep(60)

        except KeyboardInterrupt:
            logger.info("\nМониторинг прерван")
        finally:
            self.running = False
            logger.info("Мониторинг завершен")

    def _read_logs_continuously(self):
        try:
            with open(self.log_file, 'r', encoding='utf-8', errors='ignore') as f:
                f.seek(0, 2)

                while self.running:
                    line = f.readline()
                    if line:
                        info = self.parse_log_line(line)

                        if any([info['speed'], info['app_id'], info['status']]):
                            self.active_download = info

                            if info['status'] in ['Paused', 'Completed', 'Validating']:
                                logger.info(f"Статус изменен: {info['status']}")

                    else:
                        time.sleep(0.5)

        except Exception as e:
            logger.error(f"Ошибка чтения логов: {e}")
            self.running = False

    def _print_download_info(self):
        if not self.active_download:
            print(f"\n[{datetime.now().strftime('%H:%M:%S')}] Нет активных загрузок")
            return

        info = self.active_download

        print(f"Время: {info['timestamp']}")

        if info['game_name']:
            print(f"Игра: {info['game_name']}")
        elif info['app_id']:
            print(f"AppID: {info['app_id']}")
        else:
            print("Игра: Неизвестно")

        if info['status']:
            status_map = {
                'Downloading': 'Загружается',
                'Paused': 'Приостановлена',
                'Completed': 'Завершена',
                'Allocating': 'Выделяется место',
                'Processing': 'Обработка'
            }
            status = status_map.get(info['status'], info['status'])
            print(f"Статус: {status}")

        if info['speed']:
            speed = info['speed']
            unit = info['speed_unit']
            if unit == 'KB/s':
                speed = speed / 1024
                unit = 'MB/s'
            print(f"Скорость: {speed:.2f} {unit}")

    def get_current_download_info(self) -> Optional[Dict[str, Any]]:
        return self.active_download

def main():
    try:
        monitor = SteamDownloadMonitor()
        monitor.monitor_downloads(duration_minutes=5)

    except FileNotFoundError as e:
        logger.error(f"Ошибка: {e}")
        logger.info("Проверьте, что Steam установлен")
        return 1
    except Exception as e:
        logger.error(f"Ошибка: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
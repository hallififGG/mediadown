import sys
import os
import re
import time
import math
from urllib.request import Request, urlopen
from urllib.parse import urlparse

class BatchDownloader:
    def __init__(self):
        self.is_cancelled = False
        self.start_time = 0

    def clear_line(self):
        """Очищает текущую строку консоли"""
        sys.stdout.write('\r' + ' ' * 200 + '\r')
        sys.stdout.flush()

    def format_size(self, size_bytes):
        """Форматирует размер в читаемый вид (B, KB, MB, GB)"""
        if size_bytes == 0:
            return "0 B"
        size_name = ("B", "KB", "MB", "GB", "TB")
        i = int(math.floor(math.log(size_bytes, 1024)))
        p = math.pow(1024, i)
        s = round(size_bytes / p, 2)
        return f"{s} {size_name[i]}"

    def format_time(self, seconds):
        """Форматирует время в ЧЧ:ММ:СС"""
        if seconds < 0 or seconds == float('inf'):
            return "--:--:--"
        m, s = divmod(int(seconds), 60)
        h, m = divmod(m, 60)
        return f"{h:02d}:{m:02d}:{s:02d}"

    def parse_curl_command(self, cmd):
        """Извлекает URL и заголовки из команды curl"""
        url = None
        headers = {}
        
        url_match = re.search(r"(?:curl\s+)?['\"]?(https?://[^\s'\"]+)['\"]?", cmd, re.IGNORECASE)
        if url_match:
            url = url_match.group(1)
        
        header_matches = re.findall(r'-H\s+["\']([^"\']+):([^"\']+)["\']', cmd)
        for key, value in header_matches:
            headers[key.strip()] = value.strip()
            
        range_match = re.search(r'-H\s+["\']Range:\s*bytes=([^\s"\']+)["\']', cmd, re.IGNORECASE)
        if range_match:
            headers['Range'] = f"bytes={range_match.group(1)}"

        return url, headers

    def extract_urls(self, text):
        """Извлекает список URL и метаданных из ввода"""
        urls_data = []
        lines = text.strip().split('\n')
        
        for line in lines:
            line = line.strip()
            if not line:
                continue
            
            if line.startswith('curl'):
                url, headers = self.parse_curl_command(line)
                if url:
                    urls_data.append((url, headers))
            else:
                if re.match(r'^https?://', line):
                    urls_data.append((line, {}))
                    
        return urls_data

    def download_file(self, url, headers, dest_folder, file_index, total_files):
        """Скачивает один файл с отображением прогресса"""
        if self.is_cancelled:
            return False

        try:
            req = Request(url)
            req.add_header('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)')
            
            for key, value in headers.items():
                req.add_header(key, value)

            response = urlopen(req, timeout=30)
            
            parsed_url = urlparse(url)
            filename = os.path.basename(parsed_url.path)
            if not filename or '.' not in filename:
                filename = f"file_{int(time.time())}_{file_index}.dat"
            
            filepath = os.path.join(dest_folder, filename)
            total_size = int(response.headers.get('Content-Length', 0))
            downloaded = 0
            chunk_size = 8192
            
            self.start_time = time.time()
            last_update = 0
            speed_window = []

            print(f"\n[{file_index}/{total_files}] Начало загрузки: {filename}")
            print(f"URL: {url[:80]}{'...' if len(url) > 80 else ''}")
            
            with open(filepath, 'wb') as f:
                while True:
                    if self.is_cancelled:
                        print("\n⚠ Загрузка отменена пользователем.")
                        return False
                    
                    chunk = response.read(chunk_size)
                    if not chunk:
                        break
                    
                    f.write(chunk)
                    downloaded += len(chunk)
                    
                    now = time.time()
                    elapsed = now - self.start_time
                    
                    speed_window.append(len(chunk))
                    if len(speed_window) > 10:
                        speed_window.pop(0)
                    
                    if now - last_update > 0.1:
                        self.print_progress(filename, downloaded, total_size, elapsed)
                        last_update = now

            self.print_progress(filename, downloaded, total_size, elapsed, finish=True)
            print(f"\n✅ Успешно сохранено: {filepath}")
            return True

        except Exception as e:
            print(f"\n❌ Ошибка при загрузке {url}: {str(e)}")
            return False

    def print_progress(self, filename, downloaded, total, elapsed, finish=False):
        """Выводит красивую строку прогресса"""
        if total == 0:
            bar_str = "[??????????????????????????????]"
            percent_str = "??.?"
            size_str = f"{self.format_size(downloaded)} / ???"
            speed_str = "??? ?/?"
            eta_str = "ETA: --:--:--"
        else:
            percent = (downloaded / total) * 100
            bar_len = 30
            filled = int(bar_len * downloaded // total)
            bar = '█' * filled + '░' * (bar_len - filled)
            
            percent_str = f"{percent:5.1f}%"
            size_str = f"{self.format_size(downloaded)} / {self.format_size(total)}"
            
            if elapsed > 0:
                speed = downloaded / elapsed
                speed_str = f"{self.format_size(speed)}/s"
                remaining = (total - downloaded) / speed
                eta_str = f"ETA: {self.format_time(remaining)}"
            else:
                speed_str = "--- B/s"
                eta_str = "ETA: --:--:--"
            
            bar_str = f"[{bar}]"

        status_line = f"{bar_str} {percent_str} | {size_str} | Speed: {speed_str:<12} | {eta_str}"
        
        if finish:
            self.clear_line()
            print(f"[{'█' * 30}] 100.0% | {size_str} | Завершено          ")
        else:
            self.clear_line()
            sys.stdout.write(status_line)
            sys.stdout.flush()

    def run(self):
        print("=" * 70)
        print("              BATCH DOWNLOADER - Консольная версия")
        print("=" * 70)
        print("Вставьте список URL или curl-команд (по одной на строку).")
        print("Для запуска нажмите Enter на пустой строке.")
        print("-" * 70)
        
        lines = []
        empty_lines_count = 0
        
        while True:
            try:
                line = input()
                if line.strip() == "":
                    empty_lines_count += 1
                    if empty_lines_count >= 1 and len(lines) > 0:
                        break
                    if len(lines) == 0:
                        continue
                else:
                    empty_lines_count = 0
                    lines.append(line)
            except EOFError:
                break
            except KeyboardInterrupt:
                print("\nОтменено.")
                return

        if not lines:
            print("Нет данных для загрузки.")
            return

        default_folder = os.getcwd()
        folder_input = input(f"\nПапка для сохранения [{default_folder}]: ").strip()
        dest_folder = folder_input if folder_input else default_folder
        
        if not os.path.exists(dest_folder):
            try:
                os.makedirs(dest_folder)
                print(f"✓ Папка создана: {dest_folder}")
            except Exception as e:
                print(f"Ошибка создания папки: {e}")
                return

        urls_data = self.extract_urls("\n".join(lines))
        
        if not urls_data:
            print("Не найдено корректных URL.")
            return

        print(f"\n📦 Найдено файлов: {len(urls_data)}")
        print(f"📁 Сохранение в: {dest_folder}")
        print("-" * 70)
        
        for i, (url, headers) in enumerate(urls_data, 1):
            if self.is_cancelled:
                break
            self.download_file(url, headers, dest_folder, i, len(urls_data))
            
        print("\n" + "=" * 70)
        if self.is_cancelled:
            print("Процесс завершен досрочно.")
        else:
            print("✅ Все загрузки завершены!")
        print("=" * 70)

if __name__ == "__main__":
    try:
        downloader = BatchDownloader()
        downloader.run()
    except KeyboardInterrupt:
        print("\n\nПрограмма прервана пользователем.")
    except Exception as e:
        print(f"\nКритическая ошибка: {e}")

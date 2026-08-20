#!/usr/bin/env python3
"""
Batch Video Downloader v1.0 (Console)
Умная загрузка видео из curl-команд и сырых URL
С красивым текстовым прогресс-баром: статус, скорость, размер
"""

import re
import os
import sys
import time
import subprocess
import shutil
import urllib.parse
from pathlib import Path
from dataclasses import dataclass
from typing import Optional, Dict, List
from datetime import datetime


def find_curl() -> Optional[str]:
    """Найти curl в системе"""
    return shutil.which("curl")


@dataclass
class DownloadTask:
    """Задача на скачивание"""
    task_type: str
    url: str
    range_header: Optional[str]
    headers: Dict[str, str]
    output_file: str


class ProgressBar:
    """Красивый текстовый прогресс-бар"""
    
    def __init__(self):
        self.start_time = 0
        self.last_update = 0
        
    def format_size(self, size_bytes: int) -> str:
        """Форматировать размер"""
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if abs(size_bytes) < 1024.0:
                return f"{size_bytes:.2f} {unit}"
            size_bytes /= 1024.0
        return f"{size_bytes:.2f} PB"
    
    def format_speed(self, speed_bytes: float) -> str:
        """Форматировать скорость"""
        return self.format_size(speed_bytes) + "/s"
    
    def format_time(self, seconds: float) -> str:
        """Форматировать время"""
        if seconds < 60:
            return f"{int(seconds)}s"
        elif seconds < 3600:
            mins = int(seconds // 60)
            secs = int(seconds % 60)
            return f"{mins}m {secs}s"
        else:
            hours = int(seconds // 3600)
            mins = int((seconds % 3600) // 60)
            return f"{hours}h {mins}m"
    
    def update(self, filename: str, downloaded: int, total: int):
        """Обновить прогресс-бар"""
        current_time = time.time()
        
        if current_time - self.last_update < 0.1:
            return
            
        self.last_update = current_time
        
        if self.start_time == 0:
            self.start_time = current_time
        
        percent = (downloaded / total * 100) if total > 0 else 0
        elapsed = current_time - self.start_time
        speed = downloaded / elapsed if elapsed > 0 and downloaded > 0 else 0
        
        eta = "--:--"
        if speed > 0 and total > downloaded:
            remaining = total - downloaded
            eta = self.format_time(remaining / speed)
        
        bar_width = 50
        filled = int(bar_width * percent / 100)
        bar = "█" * filled + "░" * (bar_width - filled)
        
        status_line = (
            f"\r📥 {filename[:40]:<40} | "
            f"[{bar}] {percent:5.1f}% | "
            f"💾 {self.format_size(downloaded):>10} / {self.format_size(total):>10} | "
            f"⚡ {self.format_speed(speed):>12} | "
            f"⏱️  ETA: {eta:>8}"
        )
        
        sys.stdout.write(status_line)
        sys.stdout.flush()
    
    def finish(self, success: bool, filename: str):
        """Завершить отображение"""
        status = "✅ УСПЕШНО" if success else "❌ ОШИБКА"
        sys.stdout.write(f"\n📁 {filename} - {status}\n\n")
        sys.stdout.flush()
        self.start_time = 0


class SmartParser:
    """Парсер curl-команд и URL"""

    @staticmethod
    def get_filename_from_url(url: str) -> str:
        """Извлечь имя файла из URL"""
        try:
            match = re.search(r'file=([^&]+)', url)
            if match:
                decoded = urllib.parse.unquote(match.group(1))
                filename = os.path.basename(decoded)
                if filename and '.' in filename:
                    return filename

            parsed = urllib.parse.urlparse(url)
            path_parts = [p for p in parsed.path.split('/') if p]
            
            if len(path_parts) >= 2:
                return f"{path_parts[-2]}-{path_parts[-1]}"
            elif len(path_parts) == 1:
                return path_parts[0]
        except Exception:
            pass
        
        return "video.mp4"

    @staticmethod
    def parse_curl_command(cmd: str) -> Optional[DownloadTask]:
        """Распарсить curl-команду"""
        cmd = re.sub(r'^\s*curl(?:\.exe)?\s+', '', cmd).strip()
        
        url = None
        match = re.search(r'(https?://[^\s"\'\\]+)', cmd)
        if match:
            url = match.group(1)
        else:
            match = re.match(r'^"([^"]+)"', cmd)
            if match:
                url = match.group(1)
            else:
                match = re.match(r"^'([^']+)'", cmd)
                if match:
                    url = match.group(1)
        
        if not url:
            return None
        
        url = url.strip().strip('"\'')
        
        headers = {}
        header_matches = re.findall(r'-H\s+["\']([^"\']+)["\']', cmd)
        for h in header_matches:
            if ':' in h:
                key, val = h.split(':', 1)
                key = key.strip()
                val = val.strip()
                if key.lower() == 'range':
                    key = 'Range'
                headers[key] = val
        
        range_header = headers.pop('Range', None)
        
        return DownloadTask(
            task_type="Curl",
            url=url,
            range_header=range_header,
            headers=headers,
            output_file=SmartParser.get_filename_from_url(url)
        )

    @staticmethod
    def parse_smart_tasks(raw_text: str) -> List[DownloadTask]:
        """Распарсить текст и извлечь задачи"""
        clean_text = re.sub(r'\\\s*\r?\n', ' ', raw_text)
        clean_text = re.sub(r'\^\s*\r?\n', ' ', clean_text)
        
        tasks = []
        found_urls = set()
        
        lines = clean_text.split('\n')
        current_cmd = ""
        
        for line in lines:
            if re.match(r'(?i)^\s*curl(?:\.exe)?\s+', line):
                if current_cmd:
                    parsed = SmartParser.parse_curl_command(current_cmd)
                    if parsed:
                        tasks.append(parsed)
                        found_urls.add(parsed.url.lower())
                current_cmd = line
            elif current_cmd:
                current_cmd += " " + line
        
        if current_cmd:
            parsed = SmartParser.parse_curl_command(current_cmd)
            if parsed:
                tasks.append(parsed)
                found_urls.add(parsed.url.lower())
        
        media_pattern = r'https?://[^\s"\'<>]+?\.(mp4|mkv|webm|m3u8|ts|mp3|flac|aac|mov)(\?[^\s"\'<>]*)?'
        for match in re.finditer(media_pattern, clean_text, re.IGNORECASE):
            url = match.group(0)
            normalized = url.lower()
            if normalized not in found_urls:
                found_urls.add(normalized)
                tasks.append(DownloadTask(
                    task_type="RawUrl",
                    url=url,
                    range_header=None,
                    headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                        "Accept": "*/*",
                        "Accept-Language": "en-US,en;q=0.9,ru;q=0.8"
                    },
                    output_file=SmartParser.get_filename_from_url(url)
                ))
        
        return tasks


def download_file(curl_exe: str, url: str, headers: Dict[str, str], 
                  range_header: Optional[str], out_file: str, 
                  progress_bar: ProgressBar, filename: str) -> bool:
    """Скачать файл с прогрессом"""
    
    args = ['-s', '-S', '-L', '-k', '-f', '--progress-bar']
    
    for key, val in headers.items():
        args.extend(['-H', f"{key}: {val}"])
    
    if range_header:
        args.extend(['-H', f"Range: {range_header}"])
    
    args.extend(['-o', out_file, url])

    try:
        process = subprocess.Popen(
            [curl_exe] + args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1
        )

        # Получаем размер файла заранее через HEAD запрос
        total_size = 0
        try:
            head_process = subprocess.Popen(
                [curl_exe, '-s', '-I', '-k', url],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True
            )
            head_out, _ = head_process.communicate(timeout=10)
            for line in head_out.split('\n'):
                if line.lower().startswith('content-length:'):
                    total_size = int(line.split(':')[1].strip())
                    break
        except:
            pass

        # Читаем вывод curl
        while True:
            line = process.stdout.readline()
            if not line and process.poll() is not None:
                break
            
            # Парсим прогресс из вывода curl
            parts = line.strip().split()
            if len(parts) >= 8:
                try:
                    received_pct = float(parts[1]) if parts[1] != '-' else 0
                    if total_size > 0 and received_pct > 0:
                        downloaded = int(total_size * received_pct / 100)
                        progress_bar.update(filename, downloaded, total_size)
                except (ValueError, IndexError):
                    pass

        exit_code = process.returncode
        success = exit_code == 0
        
        # Если не получили размер, попробуем из файла
        if total_size == 0 and os.path.exists(out_file):
            total_size = os.path.getsize(out_file)
            progress_bar.update(filename, total_size, total_size)
        
        progress_bar.finish(success, filename)
        return success

    except Exception as e:
        print(f"\n❌ ERROR: {e}")
        return False


def main():
    """Точка входа"""
    print("=" * 80)
    print("🎬 Batch Video Downloader v1.0 (Console)")
    print("=" * 80)
    
    # Проверяем curl
    curl_path = find_curl()
    if not curl_path:
        print("❌ ERROR: curl not found. Please install curl.")
        sys.exit(1)
    
    print(f"✅ curl found: {curl_path}\n")
    
    # Спрашиваем путь к файлу с командами или вставляем из stdin
    print("Enter curl commands or URLs (one per line). Empty line to start:")
    print("(Or press Ctrl+D to finish input)\n")
    
    lines = []
    try:
        while True:
            line = input()
            if not line.strip():
                break
            lines.append(line)
    except EOFError:
        pass
    
    if not lines:
        print("❌ No input provided")
        sys.exit(1)
    
    input_text = '\n'.join(lines)
    
    # Парсим задачи
    tasks = SmartParser.parse_smart_tasks(input_text)
    if not tasks:
        print("❌ No valid URLs found")
        sys.exit(1)
    
    print(f"\n📋 Found {len(tasks)} download task(s)\n")
    
    # Спрашиваем папку для сохранения
    output_dir = input("Output folder (press Enter for current): ").strip()
    if not output_dir:
        output_dir = os.getcwd()
    
    os.makedirs(output_dir, exist_ok=True)
    print(f"📁 Output directory: {output_dir}\n")
    
    # Группируем по имени файла
    groups: Dict[str, List[DownloadTask]] = {}
    for task in tasks:
        if task.output_file not in groups:
            groups[task.output_file] = []
        groups[task.output_file].append(task)
    
    # Скачиваем
    progress_bar = ProgressBar()
    completed = 0
    failed = 0
    
    for filename, parts in groups.items():
        print(f"\n{'='*80}")
        print(f"📥 Processing: {filename} ({len(parts)} part(s))")
        print('='*80)
        
        if len(parts) == 1:
            # Одиночный файл
            part = parts[0]
            out_path = os.path.join(output_dir, filename)
            
            success = download_file(
                curl_path, part.url, part.headers, 
                part.range_header, out_path, progress_bar, filename
            )
            
            if success:
                completed += 1
            else:
                failed += 1
        else:
            # Много частей - скачиваем и合并яем
            temp_files = []
            all_success = True
            
            for i, part in enumerate(parts):
                temp_file = os.path.join(output_dir, f"temp_part_{i+1}.part")
                print(f"\n  Part {i+1}/{len(parts)}:")
                
                success = download_file(
                    curl_path, part.url, part.headers,
                    part.range_header, temp_file, progress_bar, f"part_{i+1}"
                )
                
                if success:
                    temp_files.append(temp_file)
                else:
                    all_success = False
                    break
            
            if all_success and temp_files:
                # Объединяем
                final_path = os.path.join(output_dir, filename)
                print(f"\n🔗 Merging {len(temp_files)} parts into {filename}...")
                
                try:
                    with open(final_path, 'wb') as outfile:
                        for temp_file in temp_files:
                            with open(temp_file, 'rb') as infile:
                                shutil.copyfileobj(infile, outfile)
                            os.remove(temp_file)
                    
                    print(f"✅ Merged successfully: {final_path}")
                    completed += 1
                except Exception as e:
                    print(f"❌ Merge error: {e}")
                    failed += 1
            else:
                # Очищаем временные файлы
                for f in temp_files:
                    if os.path.exists(f):
                        os.remove(f)
                failed += 1
    
    # Итоги
    print("\n" + "=" * 80)
    print(f"🎉 ALL DONE!")
    print(f"   ✅ Completed: {completed}")
    print(f"   ❌ Failed: {failed}")
    print("=" * 80)


if __name__ == "__main__":
    main()

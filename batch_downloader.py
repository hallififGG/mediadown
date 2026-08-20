#!/usr/bin/env python3
"""
Batch Video Downloader v1.0 (Python)
Умная загрузка видео из curl-команд и сырых URL
С красивым прогресс-баром: статус, скорость, размер
"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
import re
import os
import sys
import time
import threading
import urllib.parse
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, Dict, List, Any
from collections import defaultdict
from datetime import datetime
import subprocess
import shutil

# Проверка наличия curl
def find_curl() -> Optional[str]:
    """Найти curl в системе"""
    curl_path = shutil.which("curl")
    return curl_path


@dataclass
class DownloadTask:
    """Задача на скачивание"""
    task_type: str  # "Curl" или "RawUrl"
    url: str
    range_header: Optional[str]
    headers: Dict[str, str]
    output_file: str


@dataclass
class DownloadProgress:
    """Прогресс текущей загрузки"""
    current_file: str = ""
    total_size: int = 0
    downloaded: int = 0
    speed: float = 0.0  # байт/сек
    percent: float = 0.0
    status: str = "Ожидание"
    elapsed_time: float = 0.0
    eta: str = ""


class SmartParser:
    """Умный парсер curl-команд и URL"""

    @staticmethod
    def get_filename_from_url(url: str) -> str:
        """Извлечь имя файла из URL"""
        try:
            # Проверяем параметр file=
            match = re.search(r'file=([^&]+)', url)
            if match:
                decoded = urllib.parse.unquote(match.group(1))
                filename = os.path.basename(decoded)
                if filename and '.' in filename:
                    return filename

            # Парсим URL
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
    def get_group_key(url: str) -> str:
        """Получить ключ для группировки частей одного файла"""
        base = url.split('?')[0]
        base = re.sub(r'\d+(?=\.[a-zA-Z0-9]+$)', '', base)
        return base.lower()

    @staticmethod
    def parse_curl_command(cmd: str) -> Optional[DownloadTask]:
        """Распарсить curl-команду"""
        cmd = re.sub(r'^\s*curl(?:\.exe)?\s+', '', cmd).strip()
        
        # Извлекаем URL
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
        
        # Парсим заголовки -H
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
        
        # Извлекаем Range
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
        # Объединяем разорванные строки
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
        
        # Обрабатываем последнюю команду
        if current_cmd:
            parsed = SmartParser.parse_curl_command(current_cmd)
            if parsed:
                tasks.append(parsed)
                found_urls.add(parsed.url.lower())
        
        # Ищем сырые URL медиафайлов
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
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                        "Accept": "*/*",
                        "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
                        "Sec-Fetch-Dest": "video",
                        "Sec-Fetch-Mode": "no-cors"
                    },
                    output_file=SmartParser.get_filename_from_url(url)
                ))
        
        return tasks


class DownloadManager:
    """Менеджер загрузок с поддержкой прогресса"""

    def __init__(self, progress_callback=None, log_callback=None, cancel_check=None):
        self.progress_callback = progress_callback
        self.log_callback = log_callback
        self.cancel_check = cancel_check
        self.temp_files = []

    def log(self, msg: str):
        """Логирование сообщения"""
        if self.log_callback:
            timestamp = datetime.now().strftime("%H:%M:%S")
            self.log_callback(f"[{timestamp}] {msg}")

    def invoke_curl(self, curl_exe: str, url: str, headers: Dict[str, str], 
                    range_header: Optional[str], out_file: str) -> tuple[bool, int]:
        """Выполнить curl с отслеживанием прогресса"""
        if not url or not url.strip():
            self.log("ERROR: Empty URL")
            return False, 99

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

            # Читаем вывод curl для парсинга прогресса
            output_lines = []
            while True:
                if self.cancel_check and self.cancel_check():
                    process.terminate()
                    return False, -1
                
                line = process.stdout.readline()
                if not line and process.poll() is not None:
                    break
                if line:
                    output_lines.append(line)
                    # curl выводит прогресс в stderr, но мы перенаправили в stdout
                    # Парсим строки прогресса
                    self._parse_curl_progress(line)

            exit_code = process.returncode
            
            if exit_code != 0:
                error_msg = ''.join(output_lines).strip()
                self.log(f"CURL ERROR (code {exit_code}): {error_msg}")
                return False, exit_code

            return True, 0

        except Exception as e:
            self.log(f"ERROR executing curl: {e}")
            return False, 99

    def _parse_curl_progress(self, line: str):
        """Парсинг прогресса из вывода curl"""
        # curl --progress-bar выводит: % Total % Received % Xferd Average Speed Time Time Time Current
        # Пример:  0.0  0.0    0     0      0      0 --:--:-- --:--:-- --:--:--  0.0
        parts = line.strip().split()
        if len(parts) >= 8:
            try:
                # Формат: % Total % Received % Xferd ... Current Speed
                received_pct = float(parts[1]) if parts[1] != '-' else 0
                speed_str = parts[-1] if parts[-1] != '-' else '0'
                
                # Конвертируем скорость
                speed_val = float(speed_str) if speed_str.replace('.', '').isdigit() else 0
                
                if self.progress_callback:
                    prog = DownloadProgress(
                        status="Загрузка",
                        percent=received_pct,
                        speed=speed_val * 1024  # curl показывает в KB/s
                    )
                    self.progress_callback(prog)
            except (ValueError, IndexError):
                pass

    def download_and_merge(self, parts: List[DownloadTask], output_dir: str,
                          curl_exe: str, always_merge: bool, group_name: str) -> Optional[str]:
        """Скачать и объединить части"""
        need_merge = len(parts) > 1 or always_merge
        
        if need_merge:
            # Сортируем части
            def sort_key(p):
                if p.range_header and re.search(r'bytes=(\d+)-', p.range_header):
                    return int(re.search(r'bytes=(\d+)-', p.range_header).group(1))
                elif re.search(r'(\d+)(?=\.[a-zA-Z0-9]+$)', p.url):
                    match = re.search(r'(\d+)(?=\.[a-zA-Z0-9]+$)', p.url)
                    return int(match.group(1)) if match else 0
                return 0

            sorted_parts = sorted(parts, key=sort_key)
            
            # Проверка первой части
            first = sorted_parts[0]
            if first.range_header and not re.search(r'bytes=0-', first.range_header):
                self.log("WARNING: First part does not start from byte 0")

            temp_files = []
            part_count = len(sorted_parts)
            self.log(f"Merging {part_count} parts into: {group_name}")

            for i, part in enumerate(sorted_parts):
                if self.cancel_check and self.cancel_check():
                    self.log("Download cancelled, cleaning up")
                    for f in temp_files:
                        if os.path.exists(f):
                            os.remove(f)
                    return None

                current_num = i + 1
                
                if not part.url or not part.url.strip():
                    self.log(f"ERROR: Part {current_num} has empty URL")
                    for f in temp_files:
                        if os.path.exists(f):
                            os.remove(f)
                    return None

                temp_file = os.path.join(output_dir, f"temp_part_{current_num}.part")
                temp_file = self._unique_filepath(temp_file)

                self.log(f"Downloading part {current_num} of {part_count}...")
                
                success, _ = self.invoke_curl(
                    curl_exe, part.url, part.headers, part.range_header, temp_file
                )
                
                if not success:
                    self.log("ERROR downloading part, removing temp file")
                    if os.path.exists(temp_file):
                        os.remove(temp_file)
                    for f in temp_files:
                        if os.path.exists(f):
                            os.remove(f)
                    return None

                if os.path.exists(temp_file):
                    file_size = os.path.getsize(temp_file)
                    if file_size < 10240 and part_count == 1:
                        self.log(f"WARNING: Downloaded file is too small ({file_size} bytes)")
                    temp_files.append(temp_file)
                else:
                    self.log("ERROR: temp file not created")
                    return None

            if self.cancel_check and self.cancel_check():
                self.log("Merge cancelled, cleaning up")
                for f in temp_files:
                    if os.path.exists(f):
                        os.remove(f)
                return None

            # Объединяем файлы
            out_path = os.path.join(output_dir, group_name)
            out_path = self._unique_filepath(out_path)
            self.log(f"Merging parts into {out_path}...")

            try:
                with open(out_path, 'wb') as out_f:
                    for temp_f in temp_files:
                        with open(temp_f, 'rb') as in_f:
                            shutil.copyfileobj(in_f, out_f)
                
                self.log(f"Merge completed: {out_path}")
                
                # Удаляем временные файлы
                for f in temp_files:
                    if os.path.exists(f):
                        os.remove(f)
                
                return out_path

            except Exception as e:
                self.log(f"ERROR during merge: {e}")
                if os.path.exists(out_path):
                    os.remove(out_path)
                return None
        else:
            # Одиночный файл
            part = parts[0]
            
            if not part.url or not part.url.strip():
                self.log("ERROR: Single part has empty URL")
                return None

            if part.range_header and not re.search(r'bytes=0-', part.range_header):
                self.log("WARNING: Single part does not start from byte 0")

            out_path = os.path.join(output_dir, group_name)
            out_path = self._unique_filepath(out_path)

            self.log(f"Downloading single file: {group_name}")
            
            success, _ = self.invoke_curl(
                curl_exe, part.url, part.headers, part.range_header, out_path
            )
            
            if not success:
                self.log("ERROR downloading, removing possible error page")
                if os.path.exists(out_path):
                    os.remove(out_path)
                return None
            
            return out_path

    def _unique_filepath(self, path: str) -> str:
        """Создать уникальный путь если файл существует"""
        if not os.path.exists(path):
            return path
        
        directory = os.path.dirname(path)
        base = os.path.splitext(os.path.basename(path))[0]
        ext = os.path.splitext(os.path.basename(path))[1]
        
        i = 1
        while True:
            new_path = os.path.join(directory, f"{base}_{i}{ext}")
            if not os.path.exists(new_path):
                return new_path
            i += 1


class BatchDownloaderGUI:
    """Основной класс GUI приложения"""

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Batch Video Downloader v1.0 (Python)")
        self.root.geometry("900x750")
        self.root.resizable(False, False)
        self.root.configure(bg='#f0f0f0')

        # Переменные состояния
        self.cancel_download = False
        self.log_file = None
        self.current_progress = DownloadProgress()

        self._setup_ui()
        self._setup_styles()

    def _setup_styles(self):
        """Настроить стили виджетов"""
        style = ttk.Style()
        style.theme_use('clam')
        
        # Стиль для прогресс-бара
        style.configure('Custom.Horizontal.TProgressbar',
                       background='#4CAF50',
                       troughcolor='#e0e0e0',
                       borderwidth=0,
                       lightcolor='#4CAF50',
                       darkcolor='#388E3C')
        
        # Стиль для кнопок
        style.configure('TButton',
                       font=('Segoe UI', 9),
                       padding=5)
        
        style.map('TButton',
                 background=[('active', '#2196F3'), ('!active', '#e0e0e0')])

    def _setup_ui(self):
        """Создать интерфейс"""
        # Основной фрейм
        main_frame = ttk.Frame(self.root, padding=10)
        main_frame.pack(fill=tk.BOTH, expand=True)

        # Заголовок
        title_label = ttk.Label(
            main_frame,
            text="Paste cURL commands, raw media links, or any text with URLs:",
            font=('Segoe UI', 10)
        )
        title_label.pack(anchor='w', pady=(0, 5))

        # Текстовое поле для ввода
        self.text_widget = scrolledtext.ScrolledText(
            main_frame,
            height=8,
            font=('Consolas', 9),
            bg='white',
            fg='black',
            wrap=tk.WORD
        )
        self.text_widget.pack(fill=tk.X, pady=(0, 10))

        # Привязка Ctrl+V
        self.text_widget.bind('<Control-v>', self._on_paste)
        self.text_widget.bind('<Control-V>', self._on_paste)

        # Фрейм для выбора папки
        folder_frame = ttk.Frame(main_frame)
        folder_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(folder_frame, text="Save folder:", width=12).pack(side=tk.LEFT)
        
        self.folder_var = tk.StringVar(value=os.getcwd())
        self.folder_entry = ttk.Entry(folder_frame, textvariable=self.folder_var, width=60)
        self.folder_entry.pack(side=tk.LEFT, padx=5)
        
        browse_btn = ttk.Button(folder_frame, text="Browse...", command=self._browse_folder)
        browse_btn.pack(side=tk.LEFT)

        # Чекбокс для объединения
        self.merge_var = tk.BooleanVar(value=True)
        merge_chk = ttk.Checkbutton(
            main_frame,
            text="Always merge parts (if multiple)",
            variable=self.merge_var
        )
        merge_chk.pack(anchor='w', pady=(0, 10))

        # Фрейм для кнопок управления
        btn_frame = ttk.Frame(main_frame)
        btn_frame.pack(fill=tk.X, pady=(0, 10))

        # Кнопка Paste
        paste_btn = ttk.Button(btn_frame, text="Paste (Ctrl+V)", command=self._paste_from_clipboard)
        paste_btn.pack(side=tk.LEFT, padx=(0, 5))

        # Кнопка Clear Input
        clear_input_btn = ttk.Button(btn_frame, text="Clear input", command=self._clear_input)
        clear_input_btn.pack(side=tk.LEFT, padx=5)

        # Кнопка Clear Log
        clear_log_btn = ttk.Button(btn_frame, text="Clear log", command=self._clear_log)
        clear_log_btn.pack(side=tk.LEFT, padx=5)

        # Spacer
        ttk.Label(btn_frame, text="").pack(side=tk.LEFT, expand=True)

        # Кнопка Download
        self.download_btn = ttk.Button(
            btn_frame,
            text="Download all",
            command=self._start_download
        )
        self.download_btn.pack(side=tk.RIGHT, padx=5)

        # Кнопка Cancel
        self.cancel_btn = ttk.Button(
            btn_frame,
            text="Cancel",
            command=self._cancel_download,
            state=tk.DISABLED
        )
        self.cancel_btn.pack(side=tk.RIGHT, padx=5)

        # Фрейм для прогресс-бара
        progress_frame = ttk.LabelFrame(main_frame, text="Download Progress", padding=10)
        progress_frame.pack(fill=tk.X, pady=(0, 10))

        # Текущий файл
        self.file_label = ttk.Label(
            progress_frame,
            text="File: -",
            font=('Segoe UI', 9, 'bold'),
            anchor='w'
        )
        self.file_label.pack(fill=tk.X, pady=(0, 5))

        # Прогресс-бар
        self.progress_bar = ttk.Progressbar(
            progress_frame,
            mode='determinate',
            style='Custom.Horizontal.TProgressbar',
            length=800
        )
        self.progress_bar.pack(fill=tk.X, pady=(0, 5))

        # Детали прогресса
        details_frame = ttk.Frame(progress_frame)
        details_frame.pack(fill=tk.X)

        # Процент
        self.percent_label = ttk.Label(
            details_frame,
            text="0%",
            font=('Segoe UI', 10, 'bold'),
            foreground='#4CAF50',
            width=8
        )
        self.percent_label.pack(side=tk.LEFT)

        # Размер
        self.size_label = ttk.Label(
            details_frame,
            text="Size: 0 / 0 MB",
            font=('Segoe UI', 9),
            width=25
        )
        self.size_label.pack(side=tk.LEFT, padx=10)

        # Скорость
        self.speed_label = ttk.Label(
            details_frame,
            text="Speed: 0 KB/s",
            font=('Segoe UI', 9),
            width=20
        )
        self.speed_label.pack(side=tk.LEFT, padx=10)

        # Время
        self.time_label = ttk.Label(
            details_frame,
            text="ETA: --:--",
            font=('Segoe UI', 9),
            width=15
        )
        self.time_label.pack(side=tk.LEFT, padx=10)

        # Статус
        self.status_label = ttk.Label(
            details_frame,
            text="Status: Waiting",
            font=('Segoe UI', 9),
            anchor='w'
        )
        self.status_label.pack(side=tk.RIGHT)

        # Лог
        log_frame = ttk.LabelFrame(main_frame, text="Log", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True)

        self.log_widget = scrolledtext.ScrolledText(
            log_frame,
            height=15,
            font=('Consolas', 9),
            bg='#1e1e1e',
            fg='#4CAF50',
            state=tk.DISABLED
        )
        self.log_widget.pack(fill=tk.BOTH, expand=True)

        # Обработчик закрытия окна
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _on_paste(self, event):
        """Обработка вставки из буфера"""
        try:
            import tkinter.clipboard as clipboard
            text = self.root.clipboard_get()
            if text:
                self.text_widget.insert(tk.INSERT, text)
        except Exception:
            pass
        return 'break'

    def _paste_from_clipboard(self):
        """Вставить из буфера обмена"""
        try:
            text = self.root.clipboard_get()
            if text:
                self.text_widget.delete(1.0, tk.END)
                self.text_widget.insert(1.0, text)
            else:
                messagebox.showwarning("Clipboard", "Clipboard is empty")
        except Exception as e:
            messagebox.showerror("Error", f"Clipboard error: {e}")

    def _clear_input(self):
        """Очистить поле ввода"""
        self.text_widget.delete(1.0, tk.END)

    def _clear_log(self):
        """Очистить лог"""
        self.log_widget.config(state=tk.NORMAL)
        self.log_widget.delete(1.0, tk.END)
        self.log_widget.config(state=tk.DISABLED)

    def _browse_folder(self):
        """Выбрать папку для сохранения"""
        folder = filedialog.askdirectory(initialdir=self.folder_var.get())
        if folder:
            self.folder_var.set(folder)

    def _log(self, msg: str):
        """Добавить сообщение в лог"""
        self.log_widget.config(state=tk.NORMAL)
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log_widget.insert(tk.END, f"[{timestamp}] {msg}\n")
        self.log_widget.see(tk.END)
        self.log_widget.config(state=tk.DISABLED)

        # Также пишем в файл лога
        if self.log_file:
            try:
                with open(self.log_file, 'a', encoding='utf-8') as f:
                    f.write(f"[{timestamp}] {msg}\n")
            except Exception:
                pass

    def _update_progress(self, progress: DownloadProgress):
        """Обновить отображение прогресса"""
        self.current_progress = progress
        
        # Обновляем метки
        if progress.current_file:
            self.file_label.config(text=f"File: {progress.current_file}")
        
        self.percent_label.config(text=f"{progress.percent:.1f}%")
        
        # Форматируем размер
        downloaded_mb = progress.downloaded / (1024 * 1024)
        total_mb = progress.total_size / (1024 * 1024) if progress.total_size > 0 else 0
        if progress.total_size > 0:
            self.size_label.config(text=f"Size: {downloaded_mb:.2f} / {total_mb:.2f} MB")
        else:
            self.size_label.config(text=f"Size: {downloaded_mb:.2f} MB")
        
        # Форматируем скорость
        speed_kbs = progress.speed / 1024 if progress.speed > 0 else 0
        if speed_kbs >= 1024:
            self.speed_label.config(text=f"Speed: {speed_kbs/1024:.2f} MB/s")
        else:
            self.speed_label.config(text=f"Speed: {speed_kbs:.1f} KB/s")
        
        # ETA
        self.time_label.config(text=f"ETA: {progress.eta}")
        
        # Статус
        self.status_label.config(text=f"Status: {progress.status}")
        
        # Прогресс-бар
        self.progress_bar['value'] = progress.percent
        
        self.root.update_idletasks()

    def _check_cancel(self) -> bool:
        """Проверить флаг отмены"""
        return self.cancel_download

    def _start_download(self):
        """Начать загрузку в отдельном потоке"""
        self.cancel_download = False
        self.cancel_btn.config(state=tk.NORMAL)
        self.download_btn.config(state=tk.DISABLED)
        self._clear_log()

        # Создаём директорию для логов
        try:
            script_dir = os.path.dirname(os.path.abspath(__file__))
            log_dir = os.path.join(script_dir, "logs")
            os.makedirs(log_dir, exist_ok=True)
            
            log_name = f"download_log_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.txt"
            self.log_file = os.path.join(log_dir, log_name)
            
            self._log(f"Log file: {self.log_file}")
        except Exception as e:
            self.log_file = None
            self._log(f"WARNING: Could not create log file: {e}")

        # Получаем текст
        commands_text = self.text_widget.get(1.0, tk.END).strip()
        if not commands_text:
            self._log("ERROR: No text pasted.")
            self._reset_buttons()
            return

        # Проверяем папку
        working_dir = self.folder_var.get()
        if not os.path.exists(working_dir):
            try:
                os.makedirs(working_dir, exist_ok=True)
            except Exception as e:
                self._log(f"ERROR: Cannot create folder {working_dir}: {e}")
                self._reset_buttons()
                return

        # Проверяем curl
        curl_path = find_curl()
        if not curl_path:
            self._log("ERROR: curl.exe not found. Please install curl.")
            self._reset_buttons()
            return

        self._log("Analyzing text...")

        # Парсим задачи
        tasks = SmartParser.parse_smart_tasks(commands_text)
        
        if not tasks:
            self._log("ERROR: No valid cURL commands or media URLs found.")
            self._reset_buttons()
            return

        self._log(f"Found {len(tasks)} task(s).")
        self._log(f"Saving to: {working_dir}")

        # Группируем задачи
        groups = defaultdict(list)
        for task in tasks:
            key = SmartParser.get_group_key(task.url)
            groups[key].append(task)

        self._log(f"Grouped into {len(groups)} unique file(s).")

        # Запускаем загрузку в отдельном потоке
        thread = threading.Thread(
            target=self._run_downloads,
            args=(groups, working_dir, curl_path),
            daemon=True
        )
        thread.start()

    def _run_downloads(self, groups: Dict[str, List[DownloadTask]], 
                       working_dir: str, curl_path: str):
        """Выполнить загрузки (в отдельном потоке)"""
        completed = 0
        failed = 0
        always_merge = self.merge_var.get()

        for key, parts in groups.items():
            if self.cancel_download:
                break

            group_name = parts[0].output_file
            if not os.path.splitext(group_name)[1]:
                group_name += ".mp4"

            self._log(f"Processing: {group_name} (parts: {len(parts)})")

            # Создаём менеджер загрузок
            manager = DownloadManager(
                progress_callback=self._update_progress,
                log_callback=self._log,
                cancel_check=self._check_cancel
            )

            # Обновляем имя текущего файла
            self.current_progress.current_file = group_name
            self.root.after(0, lambda: self.file_label.config(text=f"File: {group_name}"))

            result_path = manager.download_and_merge(
                parts, working_dir, curl_path, always_merge, group_name
            )

            if result_path:
                self._log(f"Successfully saved: {result_path}")
                completed += 1
            else:
                self._log(f"Failed to process {group_name}")
                failed += 1

        self._log(f"ALL DONE. Completed: {completed}, Failed: {failed}")
        
        self.root.after(0, self._reset_buttons)
        self.root.after(0, lambda: self.status_label.config(text="Status: Completed"))

        # Уведомление
        if completed > 0:
            self.root.after(100, lambda: self._show_notification(completed, failed))

    def _reset_buttons(self):
        """Сбросить состояние кнопок"""
        self.cancel_btn.config(state=tk.DISABLED)
        self.download_btn.config(state=tk.NORMAL)

    def _cancel_download(self):
        """Отменить загрузку"""
        self.cancel_download = True
        self._log("Cancelling download...")
        self.status_label.config(text="Status: Cancelling...")

    def _show_notification(self, completed: int, failed: int):
        """Показать уведомление о завершении"""
        try:
            # Пробуем показать системное уведомление
            import plyer.notification
            plyer.notification.notify(
                title="Download finished",
                message=f"{completed} files downloaded, {failed} failed.",
                timeout=5
            )
        except ImportError:
            # Если plyer нет, показываем messagebox
            self.root.after(500, lambda: messagebox.showinfo(
                "Download finished",
                f"{completed} files downloaded, {failed} failed."
            ))

    def _on_close(self):
        """Обработка закрытия окна"""
        if self.cancel_btn.cget('state') == tk.NORMAL:
            if messagebox.askyesno("Confirm", "Download in progress. Close anyway?"):
                self.cancel_download = True
                self.root.destroy()
        else:
            self.root.destroy()

    def run(self):
        """Запустить приложение"""
        self.root.mainloop()


def main():
    """Точка входа"""
    app = BatchDownloaderGUI()
    app.run()


if __name__ == "__main__":
    main()

import base64
import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

APP_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "RrTextVoice")
SETTINGS_FILE = os.path.join(APP_DIR, "settings.json")
DEFAULTS = {"engine": "Windows", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini-tts", "voice": "alloy", "api_key": "", "rate": 0}


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return {**DEFAULTS, **json.load(f)}
    except (OSError, ValueError):
        return DEFAULTS.copy()


class ReaderApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Rr Text Voice")
        self.root.geometry("690x520")
        self.root.minsize(520, 400)
        self.settings = load_settings()
        self.busy = False
        self.monitoring = False
        self.live_seen = set()
        self.tts_queue = queue.Queue()
        self._ui()
        threading.Thread(target=self._tts_worker, daemon=True).start()

    def _ui(self):
        style = ttk.Style()
        style.configure("Title.TLabel", font=("Segoe UI", 19, "bold"))
        style.configure("Hint.TLabel", foreground="#607080")
        outer = ttk.Frame(self.root, padding=22)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Rr Text Voice", style="Title.TLabel").pack(anchor="w")
        ttk.Label(outer, text="Pilih bagian layar, koreksi hasil OCR, lalu dengarkan.", style="Hint.TLabel").pack(anchor="w", pady=(3, 16))
        bar = ttk.Frame(outer)
        bar.pack(fill="x", pady=(0, 10))
        self.select_btn = ttk.Button(bar, text="Pilih area layar", command=self.select_area)
        self.select_btn.pack(side="left")
        self.monitor_btn = ttk.Button(bar, text="Pantau live & baca chat", command=self.start_live_selection)
        self.monitor_btn.pack(side="left", padx=8)
        ttk.Button(bar, text="Buka gambar…", command=self.open_image).pack(side="left")
        ttk.Button(bar, text="Suara & pengaturan", command=self.settings_dialog).pack(side="right")
        ttk.Label(outer, text="Teks hasil OCR (bisa diedit)").pack(anchor="w", pady=(4, 5))
        self.text = tk.Text(outer, wrap="word", font=("Segoe UI", 11), undo=True, padx=10, pady=9, height=12)
        self.text.pack(fill="both", expand=True)
        controls = ttk.Frame(outer)
        controls.pack(fill="x", pady=(12, 0))
        self.read_btn = ttk.Button(controls, text="▶  Baca", command=self.read)
        self.read_btn.pack(side="left")
        ttk.Button(controls, text="Hentikan", command=self.stop).pack(side="left", padx=8)
        self.status = ttk.Label(controls, text="Siap", style="Hint.TLabel")
        self.status.pack(side="right")

    def select_area(self):
        self._selection_mode = "ocr"
        self.root.withdraw()
        self.root.after(250, self._show_selector)

    def start_live_selection(self):
        if self.monitoring:
            return
        self._selection_mode = "live"
        self.root.withdraw()
        self.root.after(250, self._show_selector)

    def _show_selector(self):
        try:
            from PIL import ImageGrab, ImageTk
        except ImportError:
            self.root.deiconify()
            messagebox.showerror("Perlu Pillow", "Pasang dependensi dengan: pip install -r requirements.txt")
            return
        shot = ImageGrab.grab(all_screens=True)
        overlay = tk.Toplevel(self.root)
        overlay.attributes("-fullscreen", True, "-topmost", True)
        overlay.attributes("-alpha", 0.35)
        overlay.configure(cursor="crosshair", bg="black")
        canvas = tk.Canvas(overlay, highlightthickness=0, cursor="crosshair")
        canvas.pack(fill="both", expand=True)
        photo = ImageTk.PhotoImage(shot)
        canvas.create_image(0, 0, image=photo, anchor="nw")
        canvas.image = photo
        start = [0, 0]
        rect = [None]
        def down(e):
            start[:] = [e.x, e.y]
            rect[0] = canvas.create_rectangle(e.x, e.y, e.x, e.y, outline="#38bdf8", width=3)
        def move(e):
            if rect[0]: canvas.coords(rect[0], start[0], start[1], e.x, e.y)
        def up(e):
            x1, y1 = min(start[0], e.x), min(start[1], e.y)
            x2, y2 = max(start[0], e.x), max(start[1], e.y)
            overlay.destroy()
            self.root.deiconify()
            if x2 - x1 < 8 or y2 - y1 < 8: return
            if getattr(self, "_selection_mode", "ocr") == "live":
                self.monitor_bbox = (x1, y1, x2, y2)
                self._start_monitor()
            else:
                self._ocr(shot.crop((x1, y1, x2, y2)))
        canvas.bind("<Button-1>", down)
        canvas.bind("<B1-Motion>", move)
        canvas.bind("<ButtonRelease-1>", up)
        overlay.bind("<Escape>", lambda _e: (overlay.destroy(), self.root.deiconify()))

    def _start_monitor(self):
        exe = os.environ.get("TESSERACT_EXE") or shutil.which("tesseract")
        if not exe:
            messagebox.showerror("Tesseract tidak ditemukan", "Install Tesseract OCR lalu tambahkan ke PATH, atau set variabel TESSERACT_EXE.")
            return
        self.monitoring = True
        self.live_seen.clear()
        self.status.config(text="Menyiapkan pemantauan…")
        threading.Thread(target=self._monitor_loop, args=(exe, self.monitor_bbox), daemon=True).start()

    def _monitor_loop(self, exe, bbox):
        from PIL import ImageGrab
        first_frame = True
        while self.monitoring:
            path = None
            try:
                image = ImageGrab.grab(bbox=bbox)
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
                    path = f.name
                image.save(path)
                result = subprocess.run([exe, path, "stdout", "-l", "eng+ind", "--psm", "6"], capture_output=True, text=True, timeout=15)
                if result.returncode:
                    raise RuntimeError(result.stderr.strip() or "OCR gagal")
                lines = [" ".join(line.split()) for line in result.stdout.splitlines() if len(line.strip()) > 2]
                if first_frame:
                    self.live_seen.update(lines)
                    first_frame = False
                else:
                    for line in lines:
                        if line not in self.live_seen:
                            self.live_seen.add(line)
                            self.tts_queue.put(line)
                    if len(self.live_seen) > 600:
                        self.live_seen = set(lines)
                self.root.after(0, lambda: self.status.config(text="Memantau chat live"))
            except Exception as e:
                if self.monitoring:
                    self.root.after(0, lambda msg=str(e): self.status.config(text="OCR: " + msg[:70]))
            finally:
                if path and os.path.exists(path):
                    try: os.unlink(path)
                    except OSError: pass
            for _ in range(8):
                if not self.monitoring: break
                threading.Event().wait(0.15)

    def _tts_worker(self):
        while True:
            line = self.tts_queue.get()
            if line is None:
                self.tts_queue.task_done()
                return
            try:
                self._speak(line, self.settings.copy())
            finally:
                self.tts_queue.task_done()

    def open_image(self):
        path = filedialog.askopenfilename(filetypes=[("Gambar", "*.png *.jpg *.jpeg *.bmp *.tif *.tiff"), ("Semua file", "*.*")])
        if not path: return
        try:
            from PIL import Image
            self._ocr(Image.open(path))
        except ImportError:
            messagebox.showerror("Perlu Pillow", "Pasang dependensi dengan: pip install -r requirements.txt")

    def _ocr(self, image):
        exe = os.environ.get("TESSERACT_EXE") or shutil.which("tesseract")
        if not exe:
            messagebox.showerror("Tesseract tidak ditemukan", "Install Tesseract OCR lalu tambahkan ke PATH, atau set variabel TESSERACT_EXE.")
            return
        self.status.config(text="Membaca teks…")
        def work():
            try:
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f: path = f.name
                image.save(path)
                try:
                    result = subprocess.run([exe, path, "stdout", "-l", "eng+ind"], capture_output=True, text=True, timeout=45)
                    if result.returncode: raise RuntimeError(result.stderr.strip() or "OCR gagal")
                    content = result.stdout.strip()
                finally:
                    os.unlink(path)
                self.root.after(0, lambda: self._show_ocr(content))
            except Exception as e:
                self.root.after(0, lambda: (self.status.config(text="Siap"), messagebox.showerror("OCR gagal", str(e))))
        threading.Thread(target=work, daemon=True).start()

    def _show_ocr(self, content):
        self.text.delete("1.0", "end")
        self.text.insert("1.0", content)
        self.status.config(text="OCR selesai")

    def read(self):
        content = self.text.get("1.0", "end").strip()
        if not content: return messagebox.showinfo("Belum ada teks", "Pilih area layar atau ketik teks terlebih dahulu.")
        if self.busy: return
        self.busy = True
        self.status.config(text="Menyiapkan suara…")
        threading.Thread(target=self._speak, args=(content, self.settings.copy()), daemon=True).start()

    def _speak(self, content, cfg):
        try:
            if cfg["engine"] == "Windows":
                safe = content.replace("'", "''")
                script = "Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.Rate=" + str(max(-10, min(10, int(cfg.get("rate", 0))))) + "; $s.Speak('" + safe + "')"
                proc = subprocess.Popen(["powershell", "-NoProfile", "-Command", script], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                self.speech_proc = proc
                _, err = proc.communicate()
                if proc.returncode: raise RuntimeError(err.decode(errors="replace"))
            else:
                url = cfg["base_url"].rstrip("/") + "/audio/speech"
                payload = json.dumps({"model": cfg["model"], "voice": cfg["voice"], "input": content, "response_format": "mp3"}).encode()
                headers = {"Content-Type": "application/json"}
                if cfg["api_key"]: headers["Authorization"] = "Bearer " + cfg["api_key"]
                req = Request(url, data=payload, headers=headers, method="POST")
                with urlopen(req, timeout=120) as response: audio = response.read()
                with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f: f.write(audio); path = f.name
                self.audio_path = path
                proc = subprocess.Popen(["powershell", "-NoProfile", "-Command", "Add-Type -AssemblyName presentationCore; $p=New-Object System.Windows.Media.MediaPlayer; $p.Open([uri]::new('" + path + "')); $p.Volume=1; $p.Play(); Start-Sleep -Milliseconds 500; while($p.NaturalDuration.HasTimeSpan -eq $false -or $p.Position -lt $p.NaturalDuration.TimeSpan){Start-Sleep -Milliseconds 200}; $p.Close()"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                self.speech_proc = proc
                _, err = proc.communicate()
                if proc.returncode: raise RuntimeError(err.decode(errors="replace"))
                os.unlink(path)
        except (HTTPError, URLError) as e:
            msg = getattr(e, "read", lambda: b"")().decode(errors="replace") if isinstance(e, HTTPError) else str(e)
            self.root.after(0, lambda: messagebox.showerror("Layanan suara gagal", msg))
        except Exception as e:
            self.root.after(0, lambda: messagebox.showerror("Gagal memutar", str(e)))
        finally:
            self.busy = False
            self.root.after(0, lambda: self.status.config(text="Siap"))

    def stop(self):
        self.monitoring = False
        while True:
            try: self.tts_queue.get_nowait(); self.tts_queue.task_done()
            except queue.Empty: break
        proc = getattr(self, "speech_proc", None)
        if proc and proc.poll() is None: proc.terminate()
        path = getattr(self, "audio_path", None)
        if path and os.path.exists(path):
            try: os.unlink(path)
            except OSError: pass
        self.status.config(text="Pemantauan dihentikan")

    def settings_dialog(self):
        win = tk.Toplevel(self.root)
        win.title("Suara & pengaturan")
        win.resizable(False, False)
        frame = ttk.Frame(win, padding=18)
        frame.pack(fill="both", expand=True)
        engine = tk.StringVar(value=self.settings["engine"])
        ttk.Label(frame, text="Mesin suara").grid(row=0, column=0, sticky="w", pady=5)
        ttk.Combobox(frame, textvariable=engine, values=["Windows", "API kompatibel OpenAI"], state="readonly", width=30).grid(row=0, column=1, sticky="ew", pady=5)
        values = {}
        for row, (key, label, secret) in enumerate([("base_url", "Base URL", False), ("model", "Model", False), ("voice", "Voice", False), ("api_key", "API key", True)], 1):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=5)
            var = tk.StringVar(value=self.settings[key])
            ttk.Entry(frame, textvariable=var, width=34, show="•" if secret else "").grid(row=row, column=1, sticky="ew", pady=5)
            values[key] = var
        ttk.Label(frame, text="Atur base URL endpoint /v1, model, voice, dan key penyedia Anda.", style="Hint.TLabel", wraplength=370).grid(row=5, column=0, columnspan=2, sticky="w", pady=(10, 4))
        def save():
            self.settings = {"engine": engine.get(), **{k: v.get().strip() for k, v in values.items()}, "rate": self.settings.get("rate", 0)}
            os.makedirs(APP_DIR, exist_ok=True)
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f: json.dump(self.settings, f, ensure_ascii=False, indent=2)
            win.destroy()
        ttk.Button(frame, text="Simpan", command=save).grid(row=6, column=1, sticky="e", pady=(10, 0))


if __name__ == "__main__":
    root = tk.Tk()
    ReaderApp(root)
    root.mainloop()


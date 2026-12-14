import io
import queue
import threading
import time
import tkinter as tk
import webbrowser
from datetime import datetime
from tkinter import messagebox
from urllib.parse import urlparse

import customtkinter as ctk
import requests
from PIL import Image

from config import (
    DEFAULT_MODEL,
    GROQ_API_KEY,
    WAKE_WORD,
    AUTO_LISTEN,
    REQUIRE_WAKE_WORD,
    BG,
    PANEL,
    CYAN,
    BLUE,
    WHITE,
    MUTED,
    VALID_STATES,
    STATE_COLORS,
)
from database import (
    load_memory,
    save_memory,
    search_knowledge,
    search_memory,
)
import actions
import pc_tools
import voice
from groq_client import (
    ask,
    check_connection,
    fetch_models,
    search_web,
    should_search_web,
    warm_model,
)


ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# After NICO answers, you can keep talking without repeating its name.
REPLY_WINDOW_SECONDS = 20

MAX_IMAGE_BYTES = 2_000_000
ALLOWED_IMAGE_TYPES = (
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
)


def time_greeting():
    hour = datetime.now().astimezone().hour

    if 5 <= hour < 12:
        greeting = "Good morning"
    elif 12 <= hour < 17:
        greeting = "Good afternoon"
    elif 17 <= hour < 22:
        greeting = "Good evening"
    else:
        greeting = "Hello"

    return f"{greeting}, sir. I'm NICO. How can I help you?"


def should_search_images(message):
    if not isinstance(message, str):
        return False

    text = message.lower().strip()
    return any(
        phrase in text
        for phrase in (
            "show me",
            "find image",
            "find images",
            "find photo",
            "find photos",
            "picture",
            "pictures",
            "image",
            "images",
            "wallpaper",
        )
    )


def search_images(query, max_results=4):
    """Search images. A result link opens only when the user selects it."""
    try:
        from ddgs import DDGS

        results = DDGS(timeout=8).images(
            query,
            max_results=max_results,
        )

        cleaned = []
        for result in results or []:
            if not isinstance(result, dict):
                continue

            image_url = result.get("image")
            page_url = result.get("url") or result.get("page")

            if not isinstance(image_url, str) or not isinstance(page_url, str):
                continue

            cleaned.append({
                "title": str(result.get("title") or "Image result"),
                "image_url": image_url,
                "url": page_url,
                "source": str(result.get("source") or ""),
            })

        return cleaned[:max_results]

    except Exception:
        return []


def download_preview(url):
    """Download a size-limited HTTP(S) image preview."""
    try:
        parsed = urlparse(url)

        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return None

        with requests.get(
            url,
            timeout=(3, 8),
            stream=True,
            headers={"User-Agent": "NICO-Desktop/1.0"},
        ) as response:
            response.raise_for_status()

            content_type = response.headers.get(
                "Content-Type",
                "",
            ).lower()

            if not content_type.startswith(ALLOWED_IMAGE_TYPES):
                return None

            received = bytearray()

            for chunk in response.iter_content(chunk_size=16_384):
                if not chunk:
                    continue

                received.extend(chunk)
                if len(received) > MAX_IMAGE_BYTES:
                    return None

            return bytes(received) if received else None

    except requests.RequestException:
        return None
    except Exception:
        return None


class NICOApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("NICO")
        self.geometry("1180x780")
        self.minsize(850, 600)
        self.configure(fg_color=BG)

        self.events = queue.Queue()
        self.history = load_memory()
        self.model = DEFAULT_MODEL
        self.models = [DEFAULT_MODEL]

        self.busy = False
        self.camera_busy = False
        self.closing = False
        self.nico_state = "STANDBY"

        # Grid rows are assigned explicitly so search cards appear after chat.
        self._chat_row = 0

        self.speech_enabled = tk.BooleanVar(
            master=self,
            value=True,
        )

        # Voice state
        self.handsfree = tk.BooleanVar(master=self, value=False)
        self.voice_loop = None
        self.listening = False
        self.speaking = False
        self._speak_cancel = threading.Event()
        self._speech_generation = 0
        self._last_reply_time = 0.0
        self._transcribing = 0
        self._pending_heard = []
        self._deferred_reply = ""

        # Keep CTkImage objects alive while their labels are displayed.
        self._thumbnail_refs = []

        self._build_interface()
        self._render_history()
        self.protocol("WM_DELETE_WINDOW", self.close_app)

        threading.Thread(
            target=self._load_models_worker,
            daemon=True,
            name="NICOModelLoader",
        ).start()

        self.after(100, self._process_events)
        self.after(30000, self._update_system_status)
        self.input_box.focus_set()

        if AUTO_LISTEN and GROQ_API_KEY:
            self.after(1500, self._auto_start_voice)

    def _build_interface(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.sidebar = ctk.CTkFrame(
            self,
            width=245,
            corner_radius=0,
            fg_color=PANEL,
        )
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)
        self.sidebar.grid_rowconfigure(7, weight=1)

        ctk.CTkLabel(
            self.sidebar,
            text="NICO",
            font=ctk.CTkFont(size=25, weight="bold"),
            text_color=WHITE,
        ).grid(
            row=0,
            column=0,
            padx=22,
            pady=(25, 4),
            sticky="w",
        )

        ctk.CTkLabel(
            self.sidebar,
            text="Your personal AI assistant",
            font=ctk.CTkFont(size=12),
            text_color=MUTED,
        ).grid(
            row=1,
            column=0,
            padx=23,
            pady=(0, 20),
            sticky="w",
        )

        ctk.CTkButton(
            self.sidebar,
            text="+  New chat",
            height=42,
            corner_radius=10,
            fg_color=CYAN,
            hover_color=BLUE,
            text_color="#071018",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.new_chat,
        ).grid(
            row=2,
            column=0,
            padx=15,
            pady=(0, 10),
            sticky="ew",
        )

        ctk.CTkButton(
            self.sidebar,
            text="Analyze camera",
            height=36,
            fg_color="#172A39",
            hover_color="#244258",
            command=self.analyze_camera,
        ).grid(
            row=3,
            column=0,
            padx=15,
            pady=(0, 10),
            sticky="ew",
        )

        ctk.CTkLabel(
            self.sidebar,
            text="SYSTEM",
            text_color=MUTED,
            font=ctk.CTkFont(size=10, weight="bold"),
        ).grid(
            row=4,
            column=0,
            padx=20,
            pady=(10, 8),
            sticky="w",
        )

        self.system_label = ctk.CTkLabel(
            self.sidebar,
            text="Groq: checking…",
            justify="left",
            anchor="nw",
            text_color="#B9C2CE",
            font=ctk.CTkFont(size=13),
        )
        self.system_label.grid(
            row=5,
            column=0,
            padx=20,
            sticky="nw",
        )

        bottom = ctk.CTkFrame(
            self.sidebar,
            fg_color="transparent",
        )
        bottom.grid(
            row=8,
            column=0,
            padx=15,
            pady=16,
            sticky="ew",
        )
        bottom.grid_columnconfigure(0, weight=1)

        self.model_menu = ctk.CTkOptionMenu(
            bottom,
            values=[DEFAULT_MODEL],
            command=self._change_model,
            height=35,
            fg_color="#263241",
            button_color="#34465B",
            button_hover_color="#405873",
            text_color=WHITE,
        )
        self.model_menu.grid(
            row=0,
            column=0,
            sticky="ew",
            pady=(0, 9),
        )

        ctk.CTkButton(
            bottom,
            text="Search conversation",
            height=34,
            fg_color="transparent",
            hover_color="#293544",
            border_width=1,
            border_color="#394657",
            text_color="#C7D0DA",
            command=self.open_conversation_search,
        ).grid(
            row=1,
            column=0,
            sticky="ew",
            pady=(0, 7),
        )

        ctk.CTkButton(
            bottom,
            text="Clear conversation",
            height=34,
            fg_color="transparent",
            hover_color="#293544",
            border_width=1,
            border_color="#394657",
            text_color="#C7D0DA",
            command=self.clear_conversation,
        ).grid(
            row=2,
            column=0,
            sticky="ew",
        )

        ctk.CTkSwitch(
            bottom,
            text="Speak replies",
            variable=self.speech_enabled,
            command=self._on_speech_toggle,
            onvalue=True,
            offvalue=False,
            text_color=WHITE,
        ).grid(
            row=3,
            column=0,
            sticky="w",
            pady=(10, 0),
        )

        ctk.CTkSwitch(
            bottom,
            text="Hands-free listening",
            variable=self.handsfree,
            command=self._on_handsfree_toggle,
            onvalue=True,
            offvalue=False,
            text_color=WHITE,
        ).grid(
            row=4,
            column=0,
            sticky="w",
            pady=(10, 0),
        )

        self.main = ctk.CTkFrame(
            self,
            corner_radius=0,
            fg_color=BG,
        )
        self.main.grid(row=0, column=1, sticky="nsew")
        self.main.grid_columnconfigure(0, weight=1)
        self.main.grid_rowconfigure(1, weight=1)

        topbar = ctk.CTkFrame(
            self.main,
            height=62,
            corner_radius=0,
            fg_color=BG,
        )
        topbar.grid(
            row=0,
            column=0,
            sticky="ew",
            padx=26,
        )
        topbar.grid_columnconfigure(0, weight=1)

        self.conversation_title = ctk.CTkLabel(
            topbar,
            text="Conversation",
            text_color=WHITE,
            font=ctk.CTkFont(size=16, weight="bold"),
        )
        self.conversation_title.grid(
            row=0,
            column=0,
            sticky="w",
            pady=18,
        )

        self.status_label = ctk.CTkLabel(
            topbar,
            text="● STANDBY",
            text_color=CYAN,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.status_label.grid(
            row=0,
            column=1,
            sticky="e",
            pady=18,
        )

        self.chat_scroll = ctk.CTkScrollableFrame(
            self.main,
            fg_color=BG,
            corner_radius=0,
        )
        self.chat_scroll.grid(
            row=1,
            column=0,
            sticky="nsew",
            padx=26,
            pady=(8, 12),
        )
        self.chat_scroll.grid_columnconfigure(0, weight=1)

        composer_outer = ctk.CTkFrame(
            self.main,
            fg_color=BG,
            corner_radius=0,
        )
        composer_outer.grid(
            row=2,
            column=0,
            sticky="ew",
            padx=26,
            pady=(0, 16),
        )
        composer_outer.grid_columnconfigure(0, weight=1)

        composer = ctk.CTkFrame(
            composer_outer,
            fg_color="#202B38",
            corner_radius=17,
            border_width=1,
            border_color="#344252",
        )
        composer.grid(row=0, column=0, sticky="ew")
        composer.grid_columnconfigure(0, weight=1)

        self.input_box = ctk.CTkEntry(
            composer,
            placeholder_text="Message NICO…",
            height=52,
            corner_radius=14,
            border_width=0,
            fg_color="transparent",
            text_color=WHITE,
            placeholder_text_color="#8794A3",
            font=ctk.CTkFont(size=14),
        )
        self.input_box.grid(
            row=0,
            column=0,
            padx=(15, 5),
            pady=5,
            sticky="ew",
        )
        self.input_box.bind("<Return>", self._on_enter)
        self.input_box.bind(
            "<KeyPress>",
            self._on_input_activity,
            add="+",
        )

        self.send_button = ctk.CTkButton(
            composer,
            text="↑",
            width=42,
            height=42,
            corner_radius=12,
            fg_color=CYAN,
            hover_color=BLUE,
            text_color="#071018",
            font=ctk.CTkFont(size=22, weight="bold"),
            command=self.send_message,
        )
        self.mic_button = ctk.CTkButton(
            composer,
            text="🎤",
            width=42,
            height=42,
            corner_radius=12,
            fg_color="#172A39",
            hover_color="#244258",
            font=ctk.CTkFont(size=18),
            command=self.on_mic_click,
        )
        self.mic_button.grid(
            row=0,
            column=1,
            padx=(0, 0),
            pady=7,
        )

        self.send_button.grid(
            row=0,
            column=2,
            padx=7,
            pady=7,
        )

        ctk.CTkLabel(
            composer_outer,
            text=(
                "NICO is powered by Groq. "
                "Web and image links open only when you select them."
            ),
            text_color="#718092",
            font=ctk.CTkFont(size=10),
        ).grid(
            row=1,
            column=0,
            pady=(7, 0),
        )

    def set_state(self, state):
        if state not in VALID_STATES:
            state = "STANDBY"

        self.nico_state = state
        self.status_label.configure(
            text=f"● {state}",
            text_color=STATE_COLORS[state],
        )

    def _on_input_activity(self, _event=None):
        # Typing interrupts NICO if it is talking.
        if self.speaking:
            self.stop_voice_output()

    def _on_enter(self, _event):
        self.send_message()
        return "break"

    def _add_message(self, role, content):
        is_user = role == "user"

        row = ctk.CTkFrame(
            self.chat_scroll,
            fg_color="transparent",
        )
        row.grid(
            row=self._chat_row,
            column=0,
            sticky="ew",
            pady=9,
        )
        self._chat_row += 1
        row.grid_columnconfigure(0, weight=1)

        bubble = ctk.CTkFrame(
            row,
            fg_color="#26384B" if is_user else "#1B2530",
            corner_radius=14,
            border_width=1,
            border_color="#344252" if is_user else "#283543",
        )
        bubble.grid(
            row=0,
            column=0,
            sticky="e" if is_user else "w",
            padx=(90, 0) if is_user else (0, 90),
        )

        ctk.CTkLabel(
            bubble,
            text="You" if is_user else "NICO",
            text_color="#B7C9DC" if is_user else CYAN,
            font=ctk.CTkFont(size=11, weight="bold"),
        ).pack(
            anchor="w",
            padx=14,
            pady=(10, 3),
        )

        ctk.CTkLabel(
            bubble,
            text=str(content),
            text_color=WHITE,
            justify="left",
            anchor="w",
            wraplength=650,
            font=ctk.CTkFont(size=14),
        ).pack(
            anchor="w",
            padx=14,
            pady=(0, 12),
        )

        self.after(40, self._scroll_to_bottom)

    def _scroll_to_bottom(self):
        try:
            self.chat_scroll._parent_canvas.yview_moveto(1.0)
        except (AttributeError, tk.TclError):
            pass

    def _render_history(self):
        rendered = False

        for item in self.history:
            if not isinstance(item, dict):
                continue

            role = item.get("role")
            content = item.get("content")

            if role in ("user", "assistant") and isinstance(content, str):
                self._add_message(role, content)
                rendered = True

        if not rendered:
            self._add_message("assistant", time_greeting())

    def open_conversation_search(self):
        """Show a window for searching saved conversation messages."""
        window = ctk.CTkToplevel(self)
        window.title("Search conversation")
        window.geometry("600x500")
        window.minsize(420, 350)
        window.transient(self)
        window.grab_set()
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(2, weight=1)

        ctk.CTkLabel(
            window,
            text="Search saved conversation",
            text_color=WHITE,
            font=ctk.CTkFont(size=18, weight="bold"),
        ).grid(
            row=0,
            column=0,
            padx=18,
            pady=(18, 8),
            sticky="w",
        )

        search_row = ctk.CTkFrame(
            window,
            fg_color="transparent",
        )
        search_row.grid(
            row=1,
            column=0,
            padx=18,
            pady=(0, 10),
            sticky="ew",
        )
        search_row.grid_columnconfigure(0, weight=1)

        query_box = ctk.CTkEntry(
            search_row,
            placeholder_text="Enter a word or phrase…",
        )
        query_box.grid(
            row=0,
            column=0,
            padx=(0, 8),
            sticky="ew",
        )

        results_box = ctk.CTkTextbox(
            window,
            wrap="word",
            text_color=WHITE,
        )
        results_box.grid(
            row=2,
            column=0,
            padx=18,
            pady=(0, 18),
            sticky="nsew",
        )
        results_box.insert(
            "1.0",
            "Type a search term above and press Search.",
        )
        results_box.configure(state="disabled")

        def show_results():
            query = query_box.get().strip()

            if not query:
                messagebox.showinfo(
                    "Search conversation",
                    "Enter a word or phrase to search for.",
                    parent=window,
                )
                return

            try:
                matches = search_memory(query, max_results=50)
            except Exception as error:
                messagebox.showerror(
                    "Search failed",
                    str(error),
                    parent=window,
                )
                return

            results_box.configure(state="normal")
            results_box.delete("1.0", "end")

            if not matches:
                results_box.insert(
                    "1.0",
                    f"No saved messages matched “{query}”.",
                )
            else:
                result_text = []

                for match in matches:
                    if not isinstance(match, dict):
                        continue

                    role = str(match.get("role", "message")).title()
                    content = str(match.get("content", ""))
                    result_text.append(f"{role}:\n{content}")

                results_box.insert(
                    "1.0",
                    "\n\n" + ("\n" + "─" * 36 + "\n\n").join(result_text),
                )

            results_box.configure(state="disabled")

        ctk.CTkButton(
            search_row,
            text="Search",
            width=90,
            command=show_results,
        ).grid(
            row=0,
            column=1,
        )

        query_box.bind(
            "<Return>",
            lambda _event: show_results(),
        )
        query_box.focus_set()

    def _open_link(self, url):
        if not isinstance(url, str):
            return

        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            messagebox.showerror(
                "Cannot open link",
                "Only valid HTTP and HTTPS links can be opened.",
                parent=self,
            )
            return

        try:
            webbrowser.open(url)
        except Exception as error:
            messagebox.showerror(
                "Could not open link",
                str(error),
                parent=self,
            )

    def _add_search_cards(self, web_results=None, images=None):
        web_results = web_results or []
        images = images or []

        if not web_results and not images:
            return

        panel = ctk.CTkFrame(
            self.chat_scroll,
            fg_color="#101B27",
            corner_radius=12,
            border_width=1,
            border_color="#283543",
        )
        panel.grid(
            row=self._chat_row,
            column=0,
            sticky="ew",
            pady=8,
            padx=(0, 90),
        )
        self._chat_row += 1
        panel.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            panel,
            text="Links and images",
            text_color=CYAN,
            font=ctk.CTkFont(size=12, weight="bold"),
        ).grid(
            row=0,
            column=0,
            padx=12,
            pady=(10, 5),
            sticky="w",
        )

        row = 1

        for result in web_results[:3]:
            if not isinstance(result, dict):
                continue

            title = str(result.get("title") or "Open result")
            url = result.get("url")
            snippet = str(result.get("snippet") or "")

            if url:
                ctk.CTkButton(
                    panel,
                    text=title,
                    anchor="w",
                    fg_color="transparent",
                    hover_color="#26384B",
                    text_color=WHITE,
                    command=lambda link=url: self._open_link(link),
                ).grid(
                    row=row,
                    column=0,
                    padx=8,
                    pady=(2, 0),
                    sticky="ew",
                )
                row += 1

            if snippet:
                ctk.CTkLabel(
                    panel,
                    text=snippet[:300],
                    text_color=MUTED,
                    justify="left",
                    anchor="w",
                    wraplength=560,
                ).grid(
                    row=row,
                    column=0,
                    padx=14,
                    pady=(0, 5),
                    sticky="w",
                )
                row += 1

        for result in images[:4]:
            if not isinstance(result, dict):
                continue

            preview_data = result.get("preview")

            if preview_data:
                try:
                    image = Image.open(
                        io.BytesIO(preview_data)
                    ).convert("RGB")
                    image.thumbnail((220, 150))

                    thumbnail = ctk.CTkImage(
                        light_image=image,
                        dark_image=image,
                        size=image.size,
                    )
                    self._thumbnail_refs.append(thumbnail)

                    image_label = ctk.CTkLabel(
                        panel,
                        text="",
                        image=thumbnail,
                    )
                    image_label.grid(
                        row=row,
                        column=0,
                        padx=12,
                        pady=(7, 2),
                        sticky="w",
                    )

                    page_url = result.get("url")
                    if page_url:
                        image_label.bind(
                            "<Button-1>",
                            lambda _event, link=page_url: self._open_link(link),
                        )

                    row += 1

                except Exception:
                    pass

            page_url = result.get("url")
            title = str(result.get("title") or "Open image source")

            if page_url:
                ctk.CTkButton(
                    panel,
                    text=title,
                    anchor="w",
                    fg_color="transparent",
                    hover_color="#26384B",
                    text_color=WHITE,
                    command=lambda link=page_url: self._open_link(link),
                ).grid(
                    row=row,
                    column=0,
                    padx=8,
                    pady=(2, 5),
                    sticky="ew",
                )
                row += 1

        self.after(40, self._scroll_to_bottom)

    def send_message(self):
        if self.busy or self.camera_busy:
            return

        prompt = self.input_box.get().strip()
        if not prompt:
            return

        self.input_box.delete(0, "end")
        self.stop_voice_output()
        self._add_message("user", prompt)

        self.history.append({
            "role": "user",
            "content": prompt,
        })
        save_memory(self.history)

        # Direct commands (open an app or site, time, notes) are handled
        # here instead of being sent to the AI.
        action_reply = pc_tools.resolve_confirmation(prompt)
        if action_reply is None:
            action_reply = actions.handle(prompt)
        if action_reply is not None:
            self._add_message("assistant", action_reply)
            self.history.append({
                "role": "assistant",
                "content": action_reply,
            })
            save_memory(self.history)
            self.set_state("RESPONDING")
            self.after(1200, self._return_to_standby)
            self._after_reply(action_reply, True)
            return

        history_snapshot = list(self.history[:-1])
        selected_model = self.model

        self.busy = True
        self.send_button.configure(
            state="disabled",
            text="…",
        )
        self.set_state("PROCESSING")

        threading.Thread(
            target=self._ask_worker,
            args=(selected_model, history_snapshot, prompt),
            daemon=True,
            name="NICORequest",
        ).start()

    def _ask_worker(self, model, history, prompt):
        try:
            search_attempted = should_search_web(prompt)

            web_results = (
                search_web(prompt, max_results=3)
                if search_attempted
                else []
            )

            images = []
            if should_search_images(prompt):
                for result in search_images(prompt, max_results=4):
                    preview = download_preview(result["image_url"])
                    if preview:
                        result["preview"] = preview
                    images.append(result)

            try:
                knowledge = search_knowledge(prompt)
            except Exception:
                knowledge = []

            answer, connection_ok = ask(
                model,
                history,
                prompt,
                knowledge_results=knowledge,
                web_results=web_results,
                web_search_attempted=search_attempted,
            )

            self.events.put((
                "answer",
                answer,
                connection_ok,
                web_results,
                images,
            ))

        except Exception as error:
            self.events.put((
                "answer",
                f"Sorry, I ran into a problem: {error}",
                False,
                [],
                [],
            ))

    def analyze_camera(self):
        if self.busy or self.camera_busy:
            return

        confirmed = messagebox.askyesno(
            "Camera permission",
            "NICO will capture one image from your camera and send it to "
            "Groq's cloud vision model for analysis. The image is not "
            "saved. Continue?",
            parent=self,
        )

        if not confirmed:
            return

        self.camera_busy = True
        self.set_state("PROCESSING")

        threading.Thread(
            target=self._camera_worker,
            daemon=True,
            name="NICOCamera",
        ).start()

    def _camera_worker(self):
        try:
            from camera_client import analyze_camera
            result = analyze_camera()
        except Exception as error:
            result = f"Camera analysis failed:\n{error}"

        self.events.put(("camera_result", result))

    def _load_models_worker(self):
        try:
            models = fetch_models()
            connected = check_connection()
        except Exception:
            models = [DEFAULT_MODEL]
            connected = False

        self.events.put(("models", models, connected))

        if connected:
            selected_model = (
                self.model if self.model in models else models[0]
            )
            threading.Thread(
                target=warm_model,
                args=(selected_model,),
                daemon=True,
                name="NICOModelWarmup",
            ).start()

    def _check_connection_worker(self):
        try:
            connected = check_connection()
        except Exception:
            connected = False

        self.events.put(("connection", connected))

    def _process_events(self):
        if self.closing:
            return

        try:
            while True:
                event = self.events.get_nowait()
                event_type = event[0]

                if event_type == "answer":
                    _, answer, connection_ok, web_results, images = event

                    self._add_message("assistant", answer)
                    self._add_search_cards(web_results, images)

                    self.history.append({
                        "role": "assistant",
                        "content": answer,
                    })
                    save_memory(self.history)

                    self.busy = False
                    self.send_button.configure(
                        state="normal",
                        text="↑",
                    )
                    self.set_state(
                        "RESPONDING" if connection_ok else "SYSTEM ERROR"
                    )
                    self.input_box.focus_set()
                    self.after(1200, self._return_to_standby)
                    self._after_reply(answer, connection_ok)

                elif event_type == "camera_result":
                    answer = event[1]
                    self.camera_busy = False

                    self._add_message("assistant", answer)
                    self.history.append({
                        "role": "assistant",
                        "content": answer,
                    })
                    save_memory(self.history)

                    self.set_state("RESPONDING")
                    self.after(1200, self._return_to_standby)
                    self._after_reply(answer, True)

                elif event_type == "models":
                    _, models, connected = event
                    self.models = models or [DEFAULT_MODEL]

                    if self.model not in self.models:
                        self.model = self.models[0]

                    self.model_menu.configure(values=self.models)
                    self.model_menu.set(self.model)
                    self._show_connection_status(connected)

                elif event_type == "connection":
                    self._show_connection_status(event[1])

                elif event_type == "heard":
                    self._transcribing = max(0, self._transcribing - 1)
                    self._handle_heard(event[1])

                elif event_type == "heard_failed":
                    self._transcribing = max(0, self._transcribing - 1)
                    self._add_message("assistant", event[1])
                    self._flush_deferred_reply()

                elif event_type == "user_speech_start":
                    self._on_user_speech_start()

                elif event_type == "voice_error":
                    self._on_voice_error(event[1])

                elif event_type == "loop_stopped":
                    self._on_loop_stopped()

                elif event_type == "speech_done":
                    self._on_speech_done(event[1])

        except queue.Empty:
            pass
        except tk.TclError:
            # The window may have been destroyed while a worker finished.
            return

        if not self.closing:
            self.after(100, self._process_events)

    def _show_connection_status(self, connected):
        if connected:
            self.system_label.configure(
                text=f"Groq: connected\nModel: {self.model}"
            )

            self._return_to_standby()
        else:
            self.system_label.configure(
                text=(
                    "Groq: not connected\nCheck your internet and API key"
                    if GROQ_API_KEY
                    else "Groq: no API key\nSet GROQ_API_KEY and restart"
                )
            )

            if not self.busy and not self.camera_busy:
                self.set_state("SYSTEM ERROR")

    # ------------------------------------------------------------------
    # Voice: she listens all the time, talks back, and goes quiet when
    # you start speaking.
    # ------------------------------------------------------------------
    def _reset_mic_button(self):
        if self.speaking:
            self.mic_button.configure(text="■", fg_color="#FF4D4D")
        elif self.listening:
            self.mic_button.configure(text="●", fg_color="#0A6B52")
        else:
            self.mic_button.configure(text="🎤", fg_color="#172A39")

    def _on_speech_toggle(self):
        if not self.speech_enabled.get():
            self.stop_voice_output()

    def _on_handsfree_toggle(self):
        if self.handsfree.get():
            self._start_voice_loop()
        else:
            self._stop_voice_loop()

    def _auto_start_voice(self):
        """Greet out loud and start listening, so no button is needed."""
        if self.closing:
            return

        try:
            voice.check_microphone()
        except voice.VoiceError as error:
            self._add_message("assistant", str(error))
            return

        self.handsfree.set(True)
        self._start_voice_loop()

        if self.speech_enabled.get():
            self._speak(time_greeting())

    def on_mic_click(self):
        if self.speaking:
            self.stop_voice_output()
        elif self.listening:
            self.handsfree.set(False)
            self._stop_voice_loop()
        else:
            # Hands-free is off: listen for a single request.
            self._start_voice_loop(single_shot=True)

    def _start_voice_loop(self, single_shot=False):
        if self.closing or (self.voice_loop and self.voice_loop.running):
            return

        try:
            voice.check_microphone()
        except voice.VoiceError as error:
            self.handsfree.set(False)
            messagebox.showinfo("Voice", str(error), parent=self)
            return

        self.voice_loop = voice.VoiceLoop(
            on_speech_start=self._loop_speech_start,
            on_utterance=self._loop_utterance,
            on_error=lambda message: self.events.put(("voice_error", message)),
            on_stopped=lambda: self.events.put(("loop_stopped",)),
            single_shot=single_shot,
        )
        self.voice_loop.start()
        self.listening = True
        self._reset_mic_button()
        self._return_to_standby()

    def _stop_voice_loop(self):
        if self.voice_loop is not None:
            self.voice_loop.stop()
        self.listening = False
        self._reset_mic_button()
        self._return_to_standby()

    # --- called from the listening thread -------------------------------
    def _loop_speech_start(self):
        # Silence her immediately, without waiting for the UI to catch up.
        self._speak_cancel.set()
        voice.stop_speaking()
        self.events.put(("user_speech_start",))

    def _loop_utterance(self, wav_bytes):
        self._transcribing += 1
        threading.Thread(
            target=self._transcribe_worker,
            args=(wav_bytes,),
            daemon=True,
            name="NICOTranscribe",
        ).start()

    def _transcribe_worker(self, wav_bytes):
        try:
            self.events.put(("heard", voice.transcribe(wav_bytes)))
        except voice.VoiceError as error:
            self.events.put(("heard_failed", str(error)))
        except Exception as error:
            self.events.put(("heard_failed", f"Voice problem: {error}"))

    # --- handled on the main thread ---------------------------------------
    def _on_user_speech_start(self):
        self.stop_voice_output()
        if not self.busy and not self.camera_busy:
            self.set_state("LISTENING")

    def _on_voice_error(self, message):
        self.handsfree.set(False)
        self.listening = False
        self._reset_mic_button()
        self._add_message("assistant", message)
        self.set_state("SYSTEM ERROR")
        self.after(2500, self._return_to_standby)

    def _on_loop_stopped(self):
        self.listening = False
        self._reset_mic_button()
        self._return_to_standby()

    def _handle_heard(self, text):
        text = (text or "").strip()

        if not text or voice.is_noise(text):
            self._flush_deferred_reply()
            self._return_to_standby()
            return

        recently_replied = (
            time.time() - self._last_reply_time < REPLY_WINDOW_SECONDS
        )
        woke = voice.starts_with_wake_word(text)

        # Optionally ignore speech that isn't meant for NICO.
        if (
            REQUIRE_WAKE_WORD
            and not woke
            and not recently_replied
            and not pc_tools.has_pending_confirmation()
        ):
            self._flush_deferred_reply()
            self._return_to_standby()
            return

        command = voice.strip_wake_word(text) if woke else text

        if not command:
            # They only said her name, so acknowledge and keep listening.
            self._last_reply_time = time.time()
            self._speak("Yes?")
            return

        # What they just said replaces any answer she was about to give.
        self._deferred_reply = ""

        if self._run_voice_command(command):
            return

        if self.busy or self.camera_busy:
            # She's still working on the last request; handle this next.
            self._pending_heard.append(command)
            return

        self._submit(command)

    def _submit(self, command):
        self.input_box.delete(0, "end")
        self.input_box.insert(0, command)
        self.send_message()

    def _run_voice_command(self, command):
        spoken = voice.normalize(command)

        if spoken in ("new chat", "start a new chat", "new conversation"):
            self.new_chat()
            return True

        if spoken in (
            "stop listening",
            "turn off hands free",
            "hands free off",
            "goodbye",
            "good bye",
        ):
            self.handsfree.set(False)
            self._stop_voice_loop()
            self._add_message("assistant", "Hands-free is off.")
            return True

        if spoken in (
            "analyze camera",
            "analyse camera",
            "use the camera",
            "what do you see",
            "look at me",
        ):
            self.analyze_camera()
            return True

        return False

    def _after_reply(self, answer, ok):
        self._last_reply_time = time.time()

        # They spoke while she was thinking: answer that instead.
        if self._pending_heard:
            text = " ".join(self._pending_heard)
            self._pending_heard.clear()
            self.after(50, lambda: self._submit(text))
            return

        if not (ok and answer and self.speech_enabled.get()):
            return

        talking = self.voice_loop is not None and self.voice_loop.user_talking
        if talking or self._transcribing > 0:
            # Stay quiet while they're talking; say it afterwards if still wanted.
            self._deferred_reply = answer
            return

        self._speak(answer)

    def _flush_deferred_reply(self):
        reply, self._deferred_reply = self._deferred_reply, ""
        if reply and self._transcribing == 0:
            talking = self.voice_loop is not None and self.voice_loop.user_talking
            if not talking:
                self._speak(reply)

    def _speak(self, text):
        self.stop_voice_output()
        self._speech_generation += 1
        generation = self._speech_generation
        self._speak_cancel = threading.Event()
        self.speaking = True
        self._reset_mic_button()
        self.set_state("RESPONDING")

        threading.Thread(
            target=self._speak_worker,
            args=(text, self._speak_cancel, generation),
            daemon=True,
            name="NICOSpeech",
        ).start()

    def _speak_worker(self, text, cancel, generation):
        try:
            voice.speak(text, cancel)
        finally:
            self.events.put(("speech_done", generation))

    def _on_speech_done(self, generation):
        if generation != self._speech_generation:
            return

        self.speaking = False
        self._reset_mic_button()
        self._last_reply_time = time.time()
        self._return_to_standby()

    def stop_voice_output(self):
        self._speak_cancel.set()
        voice.stop_speaking()
        self._speech_generation += 1

        if self.speaking:
            self.speaking = False
            self._reset_mic_button()

    def _return_to_standby(self):
        if self.closing or self.busy or self.camera_busy:
            return

        if self.speaking:
            self.set_state("RESPONDING")
        elif self.listening:
            self.set_state("LISTENING")
        else:
            self.set_state("STANDBY")

    def _change_model(self, selected):
        if not selected:
            return

        self.model = selected
        self.system_label.configure(
            text=f"Selected model: {selected}"
        )

        threading.Thread(
            target=warm_model,
            args=(selected,),
            daemon=True,
            name="NICOModelWarmup",
        ).start()

    def new_chat(self):
        if self.busy or self.camera_busy:
            return

        self.history = []
        save_memory(self.history)

        for child in self.chat_scroll.winfo_children():
            child.destroy()

        self._chat_row = 0
        self._thumbnail_refs.clear()
        self.conversation_title.configure(text="Conversation")
        self._add_message("assistant", time_greeting())
        self.set_state("STANDBY")

    def clear_conversation(self):
        confirmed = messagebox.askyesno(
            "Clear conversation",
            "Delete the saved conversation history?",
            parent=self,
        )

        if confirmed:
            self.new_chat()

    def _update_system_status(self):
        if self.closing:
            return

        threading.Thread(
            target=self._check_connection_worker,
            daemon=True,
            name="NICOConnectionCheck",
        ).start()

        self.after(30000, self._update_system_status)

    def close_app(self):
        if self.closing:
            return

        self.closing = True
        if self.voice_loop is not None:
            self.voice_loop.stop()
        self._speak_cancel.set()
        voice.stop_speaking()
        save_memory(self.history)
        self.destroy()


if __name__ == "__main__":
    app = NICOApp()
    app.mainloop()
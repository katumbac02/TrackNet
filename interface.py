import json
import queue
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path, PurePosixPath
from tkinter import messagebox, ttk
from typing import Any, Callable
from uuid import UUID

from dispatcher import Dispatcher


class DispatcherWindow:
    MAX_SFTP_LINE_ROWS = 500
    COLORS = {
        "background": "#f3f6fb",
        "surface": "#ffffff",
        "navy": "#172b4d",
        "muted": "#5e6c84",
        "blue": "#1769aa",
        "green": "#16825d",
        "red": "#c9372c",
        "border": "#dfe5ef",
    }

    def __init__(
        self,
        root: tk.Tk,
        dispatcher: Dispatcher,
        logger,
    ) -> None:
        self.root = root
        self.dispatcher = dispatcher
        self.logger = logger
        self.events: queue.Queue[dict] = queue.Queue()
        self.stop_event: threading.Event | None = None
        self.worker: threading.Thread | None = None
        self.monitor_stop_event: threading.Event | None = None
        self.monitor_worker: threading.Thread | None = None
        self.monitoring = False
        self.auto_send_enabled = False
        self.auto_send_stop_event: threading.Event | None = None
        self.auto_send_thread: threading.Thread | None = None
        self.auto_send_queue: queue.Queue[tuple[UUID, tuple[int, ...]]] = queue.Queue()
        self.monitored_paths: set[str] = set()
        self.monitored_paths_lock = threading.Lock()
        self.sftp_line_total = 0
        self.sftp_line_details: dict[str, dict[str, Any]] = {}
        self.sftp_positions_detected = 0
        self.sftp_refresh_pending = False
        self.active_processing_id: UUID | None = None
        self.positions_generation = 0
        self.positions_rows: list[dict] = []
        self.position_run_refs: list[tuple[UUID | None, int]] = []
        self.position_item_ids: dict[tuple[UUID, int], str] = {}
        self.sent_position_refs: set[tuple[UUID, int]] = set()
        self.sftp_position_refs: set[tuple[UUID, int]] = set()
        self.position_count_suffix = (
            "posiciones cargadas · doble clic para ver el detalle completo"
        )
        self.position_render_offset = 0
        self.position_details: dict[str, dict] = {}
        self.run_statuses: dict[str, str] = {}
        self.selected_file = tk.StringVar()
        self.start_line_var = tk.StringVar(value="")
        self.status_text = tk.StringVar(value="Listo para procesar")
        self.input_dir = dispatcher.config.sftp_root
        self.file_status = tk.StringVar(value="Cargando archivos...")
        self.file_paths: dict[str, str] = {}
        self.stats = {
            "detectados": tk.StringVar(value="0"),
            "procesados": tk.StringVar(value="0"),
            "enviados": tk.StringVar(value="0"),
            "confirmados": tk.StringVar(value="0"),
        }

        self._configure_window()
        self._build_ui()
        self.root.bind("<Configure>", self._on_window_resize)
        self.root.after_idle(self._resize_left_column)
        self.root.after(100, self._poll_events)
        self.refresh_files()
        self.refresh_history()

    def _configure_window(self) -> None:
        self.root.title("TrackNet | Dispatcher GPS")
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        width = max(640, int(screen_width * 0.95))
        height = max(500, int(screen_height * 0.90))
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 2)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(min(width, 1050), min(height, 680))
        self.root.configure(bg=self.COLORS["background"])
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            "Treeview",
            rowheight=27,
            background=self.COLORS["surface"],
            fieldbackground=self.COLORS["surface"],
            foreground=self.COLORS["navy"],
            bordercolor=self.COLORS["border"],
        )
        style.configure(
            "Treeview.Heading",
            background="#eaf0f8",
            foreground=self.COLORS["navy"],
            font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "TNotebook",
            background=self.COLORS["background"],
            borderwidth=0,
        )
        style.configure(
            "TNotebook.Tab",
            padding=(16, 8),
            font=("Segoe UI", 9, "bold"),
        )

    def _build_ui(self) -> None:
        outer = tk.Frame(self.root, bg=self.COLORS["background"], padx=24, pady=20)
        outer.pack(fill="both", expand=True)

        header = tk.Frame(outer, bg=self.COLORS["background"])
        header.pack(fill="x", pady=(0, 16))
        tk.Label(
            header,
            text="TrackNet",
            font=("Segoe UI", 22, "bold"),
            fg=self.COLORS["navy"],
            bg=self.COLORS["background"],
        ).pack(side="left")
        tk.Label(
            header,
            text="DISPATCHER GPS",
            font=("Segoe UI", 9, "bold"),
            fg=self.COLORS["muted"],
            bg=self.COLORS["background"],
        ).pack(side="left", padx=16, pady=(8, 0))

        content = tk.Frame(outer, bg=self.COLORS["background"])
        content.pack(fill="both", expand=True)
        self.left_column = tk.Frame(
            content,
            bg=self.COLORS["background"],
            width=440,
        )
        self.left_column.pack(side="left", fill="y", padx=(0, 14))
        self.left_column.pack_propagate(False)
        self.right_column = tk.Frame(content, bg=self.COLORS["background"])
        self.right_column.pack(side="left", fill="both", expand=True)

        panel = self._surface(self.left_column)
        panel.pack(fill="both", expand=True)
        tk.Label(
            panel,
            text="ENTRADA · LOGS SFTP",
            font=("Segoe UI", 10, "bold"),
            fg=self.COLORS["navy"],
            bg=self.COLORS["surface"],
        ).pack(anchor="w", padx=16, pady=(14, 7))
        actions_viewport = tk.Frame(panel, bg=self.COLORS["surface"], height=180)
        actions_viewport.pack(fill="x", padx=16, pady=(0, 10))
        actions_viewport.pack_propagate(False)
        self.actions_canvas = tk.Canvas(
            actions_viewport,
            height=180,
            bg=self.COLORS["surface"],
            highlightthickness=0,
            borderwidth=0,
        )
        actions_scrollbar = ttk.Scrollbar(
            actions_viewport,
            orient="vertical",
            command=self.actions_canvas.yview,
        )
        self.actions_canvas.configure(yscrollcommand=actions_scrollbar.set)
        self.actions_canvas.pack(side="left", fill="both", expand=True)
        actions_scrollbar.pack(side="right", fill="y")
        actions = tk.Frame(self.actions_canvas, bg=self.COLORS["surface"])
        self.actions_canvas_window = self.actions_canvas.create_window(
            (0, 0),
            window=actions,
            anchor="nw",
        )
        actions.bind("<Configure>", self._update_actions_scroll_region)
        self.actions_canvas.bind("<Configure>", self._resize_actions_content)
        self.process_button = self._button(
            actions,
            "Iniciar seguimiento",
            self.start_processing,
            self.COLORS["blue"],
            state="disabled",
        )
        self.process_button.pack(fill="x", pady=(0, 6))
        self.daily_batch_button = self._button(
            actions,
            "Seguimiento diario + envío automático",
            self.start_daily_batch,
            self.COLORS["green"],
            state="disabled",
        )
        self.daily_batch_button.pack(fill="x", pady=(0, 6))
        start_line_row = tk.Frame(actions, bg=self.COLORS["surface"])
        start_line_row.pack(fill="x", pady=(0, 6))
        tk.Label(
            start_line_row,
            text="Línea inicial (vacío = 1):",
            font=("Segoe UI", 9),
            fg=self.COLORS["navy"],
            bg=self.COLORS["surface"],
        ).pack(side="left")
        self.start_line_entry = ttk.Entry(
            start_line_row,
            textvariable=self.start_line_var,
            width=8,
        )
        self.start_line_entry.pack(side="right")
        self.reset_cursor_button = self._button(
            actions,
            "Reprocesar desde línea",
            self.reset_selected_sftp_cursors,
            "#8f5b2b",
            state="disabled",
        )
        self.reset_cursor_button.pack(fill="x", pady=(0, 6))
        self.send_button = self._button(
            actions,
            "Enviar posiciones seleccionadas",
            self.send_selected,
            self.COLORS["green"],
            state="disabled",
        )
        self.send_button.pack(fill="x", pady=(0, 6))
        self.auto_send_button = self._button(
            actions,
            "Activar envío automático",
            self.toggle_auto_send,
            "#16825d",
        )
        self.auto_send_button.pack(fill="x", pady=(0, 6))
        self.stop_button = self._button(
            actions,
            "Detener",
            self.stop_processing,
            "#6b778c",
            state="disabled",
        )
        self.stop_button.pack(fill="x", pady=(0, 6))
        self.retry_button = self._button(
            actions,
            "Reintentar envío seleccionado",
            self.retry_selected,
            self.COLORS["green"],
            state="disabled",
        )
        self.retry_button.pack(fill="x")
        self.input_path_label = tk.Label(
            panel,
            text=str(self.input_dir),
            font=("Segoe UI", 8),
            fg=self.COLORS["muted"],
            bg=self.COLORS["surface"],
            wraplength=305,
            justify="left",
        )
        self.input_path_label.pack(anchor="w", padx=16, pady=(0, 8))
        path_row = tk.Frame(panel, bg=self.COLORS["surface"])
        path_row.pack(fill="x", padx=16, pady=(0, 12))
        self.path_entry = ttk.Entry(
            path_row,
            textvariable=self.selected_file,
            state="readonly",
        )
        self.path_entry.pack(side="left", fill="x", expand=True, ipady=5)
        self.browse_button = self._button(
            path_row,
            "Actualizar",
            self.refresh_files,
            self.COLORS["blue"],
        )
        self.browse_button.pack(side="left", padx=(8, 0))

        file_header = tk.Frame(panel, bg=self.COLORS["surface"])
        file_header.pack(fill="x", padx=16, pady=(0, 5))
        tk.Label(
            file_header,
            text="Archivos disponibles",
            font=("Segoe UI", 9, "bold"),
            fg=self.COLORS["navy"],
            bg=self.COLORS["surface"],
        ).pack(side="left")
        self.refresh_files_button = self._button(
            file_header,
            "Actualizar",
            self.refresh_files,
            "#6b778c",
            state="disabled",
        )
        self.refresh_files_button.pack(side="right")

        file_list_frame = tk.Frame(panel, bg=self.COLORS["surface"])
        file_list_frame.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        self.file_tree = ttk.Treeview(
            file_list_frame,
            columns=("name", "folder", "type"),
            show="headings",
            selectmode="extended",
        )
        self.file_tree.heading("name", text="Nombre")
        self.file_tree.heading("folder", text="Carpeta")
        self.file_tree.heading("type", text="Tipo")
        self.file_tree.column("name", width=185, minwidth=130, anchor="w")
        self.file_tree.column("folder", width=115, minwidth=85, anchor="w")
        self.file_tree.column("type", width=65, minwidth=55, anchor="center")
        file_scroll = ttk.Scrollbar(
            file_list_frame,
            orient="vertical",
            command=self.file_tree.yview,
        )
        file_scroll_x = ttk.Scrollbar(
            file_list_frame,
            orient="horizontal",
            command=self.file_tree.xview,
        )
        self.file_tree.configure(
            yscrollcommand=file_scroll.set,
            xscrollcommand=file_scroll_x.set,
        )
        self.file_tree.pack(side="left", fill="both", expand=True)
        file_scroll.pack(side="right", fill="y")
        file_scroll_x.pack(side="bottom", fill="x")
        self.file_tree.bind("<<TreeviewSelect>>", self._file_selected)
        self.file_tree.bind("<Double-1>", self._file_double_clicked)
        tk.Label(
            panel,
            textvariable=self.file_status,
            font=("Segoe UI", 8),
            fg=self.COLORS["muted"],
            bg=self.COLORS["surface"],
        ).pack(anchor="w", padx=16, pady=(0, 8))

        status_panel = self._surface(self.right_column)
        status_panel.pack(fill="x", pady=(0, 12))
        tk.Label(
            status_panel,
            text="PROCESAMIENTO",
            font=("Segoe UI", 10, "bold"),
            fg=self.COLORS["navy"],
            bg=self.COLORS["surface"],
        ).pack(anchor="w", padx=16, pady=(12, 4))
        tk.Label(
            status_panel,
            textvariable=self.status_text,
            font=("Segoe UI", 9),
            fg=self.COLORS["muted"],
            bg=self.COLORS["surface"],
        ).pack(anchor="w", padx=16, pady=(0, 8))
        self.progress = ttk.Progressbar(
            status_panel,
            mode="indeterminate",
            length=240,
        )
        self.progress.pack(fill="x", padx=16, pady=(0, 12))

        cards = tk.Frame(self.right_column, bg=self.COLORS["background"])
        cards.pack(fill="x", pady=(0, 14))
        for index, (label, variable) in enumerate(self.stats.items()):
            card = self._surface(cards)
            card.pack(side="left", fill="x", expand=True, padx=(0, 10 if index < 3 else 0))
            tk.Label(
                card,
                text=label.title(),
                font=("Segoe UI", 9, "bold"),
                fg=self.COLORS["muted"],
                bg=self.COLORS["surface"],
            ).pack(anchor="w", padx=14, pady=(12, 0))
            tk.Label(
                card,
                textvariable=variable,
                font=("Segoe UI", 23, "bold"),
                fg=self.COLORS["navy"],
                bg=self.COLORS["surface"],
            ).pack(anchor="w", padx=14, pady=(0, 12))

        notebook = ttk.Notebook(self.right_column)
        notebook.pack(fill="both", expand=True)
        delivery_tab = tk.Frame(notebook, bg=self.COLORS["background"], padx=10, pady=10)
        history_tab = tk.Frame(notebook, bg=self.COLORS["background"], padx=10, pady=10)
        positions_tab = tk.Frame(notebook, bg=self.COLORS["background"], padx=10, pady=10)
        sftp_tab = tk.Frame(notebook, bg=self.COLORS["background"], padx=10, pady=10)
        notebook.add(delivery_tab, text="Actividad actual")
        notebook.add(history_tab, text="Historial")
        notebook.add(positions_tab, text="Posiciones procesadas")
        notebook.add(sftp_tab, text="Seguimiento SFTP")

        positions_panel = self._surface(positions_tab)
        positions_panel.pack(fill="both", expand=True)
        self.positions_count = tk.StringVar(value="Aún no hay posiciones cargadas")
        tk.Label(
            positions_panel,
            textvariable=self.positions_count,
            font=("Segoe UI", 9, "bold"),
            fg=self.COLORS["navy"],
            bg=self.COLORS["surface"],
        ).pack(anchor="w", padx=12, pady=(10, 4))
        tk.Label(
            positions_panel,
            text=(
                "Ctrl/Shift o Ctrl+A para seleccionar varias posiciones; "
                "doble clic para ver todos los campos."
            ),
            font=("Segoe UI", 8),
            fg=self.COLORS["muted"],
            bg=self.COLORS["surface"],
        ).pack(anchor="w", padx=12, pady=(0, 8))
        positions_tree_frame = tk.Frame(positions_panel, bg=self.COLORS["surface"])
        positions_tree_frame.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        position_columns = (
            "index",
            "registro_id",
            "fecha_hora_gps",
            "latitud",
            "longitud",
            "velocidad_kmh",
            "rumbo_grados",
            "consola_serie",
            "placa",
            "viaje_id",
            "encendido",
            "boton_panico",
            "pasajeros_a_bordo",
            "pasajeros_suben",
            "pasajeros_bajan",
            "texto",
        )
        self.positions_tree = ttk.Treeview(
            positions_tree_frame,
            columns=position_columns,
            show="headings",
            selectmode="extended",
        )
        for column, heading, width in (
            ("index", "#", 55),
            ("registro_id", "Registro ID", 95),
            ("fecha_hora_gps", "Fecha/hora GPS", 175),
            ("latitud", "Latitud", 100),
            ("longitud", "Longitud", 100),
            ("velocidad_kmh", "Velocidad km/h", 105),
            ("rumbo_grados", "Rumbo", 80),
            ("consola_serie", "Consola", 145),
            ("placa", "Placa", 90),
            ("viaje_id", "Viaje ID", 90),
            ("encendido", "Encendido", 80),
            ("boton_panico", "Botón pánico", 105),
            ("pasajeros_a_bordo", "Pasajeros", 85),
            ("pasajeros_suben", "Suben", 70),
            ("pasajeros_bajan", "Bajan", 70),
            ("texto", "Texto", 300),
        ):
            self.positions_tree.heading(column, text=heading)
            self.positions_tree.column(column, width=width, minwidth=60, anchor="w")
        position_vertical = ttk.Scrollbar(
            positions_tree_frame,
            orient="vertical",
            command=self.positions_tree.yview,
        )
        position_horizontal = ttk.Scrollbar(
            positions_tree_frame,
            orient="horizontal",
            command=self.positions_tree.xview,
        )
        self.positions_tree.configure(
            yscrollcommand=position_vertical.set,
            xscrollcommand=position_horizontal.set,
        )
        self.positions_tree.grid(row=0, column=0, sticky="nsew")
        position_vertical.grid(row=0, column=1, sticky="ns")
        position_horizontal.grid(row=1, column=0, sticky="ew")
        positions_tree_frame.grid_rowconfigure(0, weight=1)
        positions_tree_frame.grid_columnconfigure(0, weight=1)
        self.positions_tree.bind("<<TreeviewSelect>>", self._positions_selected)
        self.positions_tree.bind("<Control-a>", self._select_all_positions)
        self.positions_tree.bind("<Control-A>", self._select_all_positions)
        self.positions_tree.bind("<Double-1>", self._show_position_details)

        sftp_lines_panel = self._surface(sftp_tab)
        sftp_lines_panel.pack(fill="both", expand=True)
        self.sftp_lines_count = tk.StringVar(value="Esperando líneas del SFTP...")
        self.sftp_monitor_status = tk.StringVar(value="Seguimiento detenido")
        tk.Label(
            sftp_lines_panel,
            textvariable=self.sftp_lines_count,
            font=("Segoe UI", 9, "bold"),
            fg=self.COLORS["navy"],
            bg=self.COLORS["surface"],
        ).pack(anchor="w", padx=12, pady=(10, 4))
        tk.Label(
            sftp_lines_panel,
            textvariable=self.sftp_monitor_status,
            font=("Segoe UI", 9),
            fg=self.COLORS["green"],
            bg=self.COLORS["surface"],
        ).pack(anchor="w", padx=12, pady=(0, 4))
        tk.Label(
            sftp_lines_panel,
            text=(
                "Se muestran las últimas 500 líneas completas leídas. "
                "Doble clic para ver una línea completa."
            ),
            font=("Segoe UI", 8),
            fg=self.COLORS["muted"],
            bg=self.COLORS["surface"],
        ).pack(anchor="w", padx=12, pady=(0, 8))
        sftp_lines_frame = tk.Frame(sftp_lines_panel, bg=self.COLORS["surface"])
        sftp_lines_frame.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.sftp_lines_tree = ttk.Treeview(
            sftp_lines_frame,
            columns=("line", "source", "status", "text"),
            show="headings",
            selectmode="browse",
        )
        for column, heading, width in (
            ("line", "Línea", 75),
            ("source", "Archivo remoto", 260),
            ("status", "Estado", 135),
            ("text", "Contenido", 650),
        ):
            self.sftp_lines_tree.heading(column, text=heading)
            self.sftp_lines_tree.column(
                column,
                width=width,
                minwidth=70,
                anchor="w",
            )
        sftp_lines_vertical = ttk.Scrollbar(
            sftp_lines_frame,
            orient="vertical",
            command=self.sftp_lines_tree.yview,
        )
        sftp_lines_horizontal = ttk.Scrollbar(
            sftp_lines_frame,
            orient="horizontal",
            command=self.sftp_lines_tree.xview,
        )
        self.sftp_lines_tree.configure(
            yscrollcommand=sftp_lines_vertical.set,
            xscrollcommand=sftp_lines_horizontal.set,
        )
        self.sftp_lines_tree.grid(row=0, column=0, sticky="nsew")
        sftp_lines_vertical.grid(row=0, column=1, sticky="ns")
        sftp_lines_horizontal.grid(row=1, column=0, sticky="ew")
        sftp_lines_frame.grid_rowconfigure(0, weight=1)
        sftp_lines_frame.grid_columnconfigure(0, weight=1)
        self.sftp_lines_tree.bind("<Double-1>", self._show_sftp_line_details)

        attempts_frame = self._surface(delivery_tab)
        attempts_frame.pack(fill="x", pady=(0, 10))
        tk.Label(
            attempts_frame,
            text="Estado de los envíos",
            font=("Segoe UI", 10, "bold"),
            fg=self.COLORS["navy"],
            bg=self.COLORS["surface"],
        ).pack(anchor="w", padx=12, pady=(10, 4))
        self.attempts_tree = ttk.Treeview(
            attempts_frame,
            columns=("position", "attempt", "http", "ok", "status", "detail"),
            show="headings",
            height=4,
        )
        for column, heading, width in (
            ("position", "Posición", 75),
            ("attempt", "Intento", 75),
            ("http", "HTTP", 70),
            ("ok", "API ok", 70),
            ("status", "Estado", 110),
            ("detail", "Detalle", 550),
        ):
            self.attempts_tree.heading(column, text=heading)
            self.attempts_tree.column(column, width=width, anchor="w")
        attempts_horizontal = ttk.Scrollbar(
            attempts_frame,
            orient="horizontal",
            command=self.attempts_tree.xview,
        )
        self.attempts_tree.configure(xscrollcommand=attempts_horizontal.set)
        self.attempts_tree.pack(fill="x", padx=12)
        attempts_horizontal.pack(fill="x", padx=12, pady=(0, 12))

        log_frame = self._surface(delivery_tab)
        log_frame.pack(fill="both", expand=True)
        tk.Label(
            log_frame,
            text="Eventos y errores",
            font=("Segoe UI", 10, "bold"),
            fg=self.COLORS["navy"],
            bg=self.COLORS["surface"],
        ).pack(anchor="w", padx=12, pady=(10, 4))
        log_body = tk.Frame(log_frame, bg=self.COLORS["surface"])
        log_body.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.log_text = tk.Text(
            log_body,
            height=8,
            wrap="word",
            state="disabled",
            bg="#f8fafd",
            fg=self.COLORS["navy"],
            relief="flat",
            font=("Consolas", 9),
        )
        scrollbar = ttk.Scrollbar(log_body, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        history_header = tk.Frame(history_tab, bg=self.COLORS["background"])
        history_header.pack(fill="x", pady=(0, 8))
        tk.Label(
            history_header,
            text="Últimas ejecuciones",
            font=("Segoe UI", 12, "bold"),
            fg=self.COLORS["navy"],
            bg=self.COLORS["background"],
        ).pack(side="left")
        self._button(
            history_header,
            "Actualizar",
            self.refresh_history,
            self.COLORS["blue"],
        ).pack(side="right")

        history_frame = self._surface(history_tab)
        history_frame.pack(fill="both", expand=True)
        history_columns = (
            "id",
            "started",
            "file",
            "status",
            "total",
            "sent",
            "confirmed",
            "attempts",
            "error",
        )
        self.history_tree = ttk.Treeview(
            history_frame,
            columns=history_columns,
            show="headings",
            selectmode="browse",
        )
        for column, heading, width in (
            ("id", "ID", 75),
            ("started", "Fecha", 145),
            ("file", "Archivo", 205),
            ("status", "Estado", 90),
            ("total", "Detectados", 85),
            ("sent", "Enviados", 80),
            ("confirmed", "Confirmados", 90),
            ("attempts", "Intentos", 70),
            ("error", "Error", 270),
        ):
            self.history_tree.heading(column, text=heading)
            self.history_tree.column(column, width=width, anchor="w")
        history_scroll = ttk.Scrollbar(
            history_frame,
            orient="vertical",
            command=self.history_tree.yview,
        )
        history_scroll_x = ttk.Scrollbar(
            history_frame,
            orient="horizontal",
            command=self.history_tree.xview,
        )
        self.history_tree.configure(
            yscrollcommand=history_scroll.set,
            xscrollcommand=history_scroll_x.set,
        )
        self.history_tree.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)
        history_scroll.pack(side="right", fill="y", padx=(0, 8), pady=8)
        history_scroll_x.pack(side="bottom", fill="x", padx=8, pady=(0, 8))
        self.history_tree.bind("<<TreeviewSelect>>", self._history_selected)

    def _surface(self, parent: tk.Widget) -> tk.Frame:
        return tk.Frame(
            parent,
            bg=self.COLORS["surface"],
            highlightbackground=self.COLORS["border"],
            highlightthickness=1,
        )

    @staticmethod
    def _button(
        parent: tk.Widget,
        text: str,
        command: Callable[[], None],
        color: str,
        state: str = "normal",
    ) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=command,
            state=state,
            bg=color,
            fg="#ffffff",
            activebackground=color,
            activeforeground="#ffffff",
            disabledforeground="#dfe5ef",
            relief="flat",
            padx=12,
            pady=5,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2" if state == "normal" else "arrow",
        )

    def _update_actions_scroll_region(self, _event=None) -> None:
        self.actions_canvas.configure(
            scrollregion=self.actions_canvas.bbox("all")
        )

    def _resize_actions_content(self, event) -> None:
        self.actions_canvas.itemconfigure(
            self.actions_canvas_window,
            width=event.width,
        )

    def _on_window_resize(self, event) -> None:
        if event.widget is self.root:
            self._resize_left_column(event.width)

    def _resize_left_column(self, width: int | None = None) -> None:
        window_width = width or self.root.winfo_width()
        if window_width <= 1:
            return
        sidebar_width = max(260, min(480, int(window_width * 0.32)))
        if self.left_column.winfo_width() != sidebar_width:
            self.left_column.configure(width=sidebar_width)
        self.input_path_label.configure(wraplength=max(180, sidebar_width - 36))

    def refresh_files(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        self.file_status.set("Consultando logs en SFTP...")
        self.browse_button.configure(state="disabled")

        def load_files() -> None:
            try:
                files = self.dispatcher.list_sftp_logs(
                    self._confirm_sftp_host_key
                )
                self.events.put({"type": "sftp_files", "files": files})
            except Exception as exc:
                self.logger.exception("No se pudieron listar logs SFTP")
                self.events.put({"type": "sftp_list_error", "message": str(exc)})

        threading.Thread(
            target=load_files,
            name="tracknet-sftp-list",
            daemon=True,
        ).start()

    def _file_selected(self, _event=None) -> None:
        selection = self.file_tree.selection()
        if not selection:
            self.selected_file.set("")
            return
        selected_paths = [
            self.file_paths[item_id]
            for item_id in selection
            if item_id in self.file_paths
        ]
        if len(selected_paths) == 1:
            self.selected_file.set(selected_paths[0])
        else:
            selected_names = [
                PurePosixPath(remote_path).name for remote_path in selected_paths
            ]
            self.selected_file.set(
                f"{len(selected_paths)} seleccionados: "
                + "; ".join(selected_names)
            )
        self.path_entry.xview_moveto(1.0)
        self.status_text.set(
            f"Seleccionados {len(selected_paths)} log(s) para seguimiento"
        )
        self._set_busy(self.worker is not None and self.worker.is_alive())

    def _file_double_clicked(self, _event=None) -> None:
        self._file_selected()

    def start_processing(self) -> None:
        selected_paths = [
            self.file_paths[item_id]
            for item_id in self.file_tree.selection()
            if item_id in self.file_paths
        ]
        if not selected_paths:
            messagebox.showwarning(
                "Logs requeridos",
                "Selecciona uno o más logs SFTP para iniciar o ampliar el seguimiento.",
                parent=self.root,
            )
            return
        if (
            self.monitoring
            and self.monitor_worker
            and self.monitor_worker.is_alive()
        ):
            with self.monitored_paths_lock:
                new_paths = set(selected_paths) - self.monitored_paths
                self.monitored_paths.update(new_paths)
            if new_paths:
                message = (
                    f"Se agregaron {len(new_paths)} log(s) al seguimiento activo."
                )
                self.events.put({"type": "sftp_status", "message": message})
            else:
                self.status_text.set("Los logs seleccionados ya están en seguimiento.")
            self._set_busy(self.worker is not None and self.worker.is_alive())
            return
        if self.monitor_worker and self.monitor_worker.is_alive():
            self.status_text.set("El seguimiento anterior está finalizando.")
            return
        self._start_sftp_monitor(selected_paths)

    def _selected_daily_log_paths(self) -> list[str]:
        selected_paths = [
            self.file_paths[item_id]
            for item_id in self.file_tree.selection()
            if item_id in self.file_paths
        ]
        if not selected_paths:
            return []
        selected_folders = {
            str(PurePosixPath(path).parent) for path in selected_paths
        }
        if len(selected_folders) != 1:
            return []
        folder = PurePosixPath(selected_paths[0]).parent
        try:
            datetime.strptime(folder.name, "%Y%m%d")
        except ValueError:
            return []
        return sorted(
            (
                path
                for path in self.file_paths.values()
                if PurePosixPath(path).parent == folder
                and PurePosixPath(path).name.casefold().startswith(
                    "gestortrackme_sistema"
                )
                and PurePosixPath(path).suffix.casefold() == ".log"
            ),
            key=str.casefold,
        )

    def start_daily_batch(self) -> None:
        if self.monitoring or (
            self.monitor_worker and self.monitor_worker.is_alive()
        ):
            messagebox.showwarning(
                "Seguimiento activo",
                "Detén el seguimiento SFTP antes de iniciar el lote diario.",
                parent=self.root,
            )
            return
        if self.auto_send_enabled or (
            self.auto_send_thread and self.auto_send_thread.is_alive()
        ):
            messagebox.showwarning(
                "Envío automático activo",
                "Detén el envío automático actual antes de iniciar el lote diario.",
                parent=self.root,
            )
            return
        paths = self._selected_daily_log_paths()
        if not paths:
            messagebox.showwarning(
                "Carpeta diaria requerida",
                (
                    "Selecciona un archivo dentro de una carpeta de día "
                    "(formato YYYYMMDD). El lote incluirá todos los archivos "
                    "GestorTrackMe_Sistema*.log de esa carpeta."
                ),
                parent=self.root,
            )
            return
        if self.worker and self.worker.is_alive():
            return
        folder = PurePosixPath(paths[0]).parent
        if not messagebox.askyesno(
            "Iniciar seguimiento diario",
            (
                f"El seguimiento comenzará en {folder.name}, procesará hasta "
                "la fecha actual y ampliará el límite automáticamente cada día. "
                "No incluirá carpetas de fechas futuras.\n\n"
                "Cada archivo comenzará en su última línea completa; se omitirá "
                "el historial anterior, aunque exista un cursor guardado. Las "
                "posiciones nuevas se enviarán automáticamente. Los fallos "
                "quedan en Historial para reintento. Para reprocesar un archivo "
                "desde la línea 1, detén el seguimiento, selecciónalo y pulsa "
                "Reprocesar desde línea con el campo vacío. El seguimiento "
                "permanece activo hasta que pulses Detener. ¿Continuar?"
            ),
            parent=self.root,
        ):
            return
        self._reset_sftp_position_view()
        self._start_worker(
            lambda stop, emit: self.dispatcher.monitor_sftp_daily_logs(
                folder.name,
                stop,
                emit,
                self._confirm_sftp_host_key,
            )
        )

    def _start_sftp_monitor(self, selected_paths: list[str]) -> None:
        if self.monitor_worker and self.monitor_worker.is_alive():
            self.status_text.set("El seguimiento anterior está finalizando.")
            return
        with self.monitored_paths_lock:
            self.monitored_paths = set(selected_paths)
        self._reset_sftp_position_view()
        self.monitor_stop_event = threading.Event()
        self.monitor_worker = threading.Thread(
            target=self.dispatcher.monitor_sftp_logs,
            args=(
                self._get_monitored_paths,
                self.monitor_stop_event,
                self.events.put,
                self._confirm_sftp_host_key,
            ),
            name="tracknet-sftp-monitor",
            daemon=True,
        )
        self.monitoring = True
        self.monitor_worker.start()
        self._set_monitoring(True)

    def _reset_sftp_position_view(self) -> None:
        self.sftp_positions_detected = 0
        self.positions_generation += 1
        self.active_processing_id = None
        self.positions_rows.clear()
        self.position_run_refs.clear()
        self.position_item_ids.clear()
        self.sent_position_refs.clear()
        self.sftp_position_refs.clear()
        self.position_render_offset = 0
        self.position_details.clear()
        for item in self.positions_tree.get_children():
            self.positions_tree.delete(item)
        self.positions_count.set("Aún no hay posiciones cargadas")
        self.position_count_suffix = (
            "posiciones detectadas desde SFTP · "
            "doble clic para ver el detalle completo"
        )
        for key in ("detectados", "procesados", "enviados", "confirmados"):
            self.stats[key].set("0")

    def reset_selected_sftp_cursors(self) -> None:
        try:
            start_line = self._parse_start_line(self.start_line_var.get())
        except ValueError as exc:
            messagebox.showwarning(
                "Número de línea inválido",
                str(exc),
                parent=self.root,
            )
            return

        selected_paths = [
            self.file_paths[item_id]
            for item_id in self.file_tree.selection()
            if item_id in self.file_paths
        ]
        if not selected_paths:
            messagebox.showwarning(
                "Logs requeridos",
                "Selecciona uno o más logs SFTP para reprocesar su historial.",
                parent=self.root,
            )
            return
        if self.monitoring or (
            self.monitor_worker and self.monitor_worker.is_alive()
        ):
            messagebox.showwarning(
                "Seguimiento activo",
                "Detén el seguimiento antes de reiniciar los cursores.",
                parent=self.root,
            )
            return
        if self.auto_send_enabled or (
            self.auto_send_thread and self.auto_send_thread.is_alive()
        ):
            messagebox.showwarning(
                "Envío automático activo",
                "Detén el envío automático antes de reprocesar el archivo.",
                parent=self.root,
            )
            return
        if not messagebox.askyesno(
            "Reprocesar desde una línea",
            (
                f"Se volverán a leer los logs seleccionados desde la línea "
                f"{start_line} inclusive y se crearán posiciones nuevas. "
                "Los datos anteriores no se borrarán y podrían enviarse otra vez. "
                "¿Continuar?"
            ),
            parent=self.root,
        ):
            return

        paths_to_reset = sorted(set(selected_paths))

        def reset_cursors(
            stop: threading.Event,
            emit: Callable[[dict[str, Any]], None],
        ) -> None:
            emit(
                {
                    "type": "stage",
                    "message": f"Reiniciando {len(paths_to_reset)} cursor(s) SFTP...",
                }
            )
            if stop.is_set():
                return
            reset_count = self.dispatcher.reset_sftp_cursors_from_line(
                paths_to_reset,
                start_line,
                stop,
                self._confirm_sftp_host_key,
            )
            if stop.is_set():
                emit(
                    {
                        "type": "finished",
                        "status": "cancelled",
                        "message": "Reproceso cancelado; los cursores no se cambiaron.",
                    }
                )
                return
            emit(
                {
                    "type": "sftp_reprocess_start",
                    "paths": paths_to_reset,
                }
            )
            emit(
                {
                    "type": "finished",
                    "status": "reset",
                    "message": (
                        f"{reset_count} cursor(s) reiniciados; "
                        f"se inició la lectura desde la línea {start_line}."
                    ),
                }
            )

        self._start_worker(reset_cursors)

    @staticmethod
    def _parse_start_line(value: str) -> int:
        if not value.strip():
            return 1
        try:
            start_line = int(value.strip())
        except ValueError as exc:
            raise ValueError(
                "Ingresa un número entero positivo o deja el campo vacío."
            ) from exc
        if start_line < 1:
            raise ValueError("El número de línea debe ser mayor que cero.")
        return start_line

    def _get_monitored_paths(self) -> list[str]:
        with self.monitored_paths_lock:
            return sorted(self.monitored_paths)

    def _confirm_sftp_host_key(self, hostname: str, fingerprint: str) -> bool:
        response: queue.Queue[bool] = queue.Queue(maxsize=1)
        self.events.put(
            {
                "type": "sftp_confirm_host_key",
                "hostname": hostname,
                "fingerprint": fingerprint,
                "response": response,
            }
        )
        try:
            return response.get(timeout=180)
        except queue.Empty:
            return False

    def send_selected(self) -> None:
        if self.auto_send_enabled or (
            self.auto_send_thread and self.auto_send_thread.is_alive()
        ):
            self.status_text.set(
                "Detén el envío automático antes de iniciar un envío manual."
            )
            return
        if self.positions_tree.selection():
            selected_positions = self._selected_position_refs()
            if not selected_positions:
                self.status_text.set(
                    "No se pudo identificar la ejecución de las posiciones seleccionadas."
                )
                return
            self._reset_sftp_position_view()
            self._start_worker(
                lambda stop, emit: self.dispatcher.send_selected_positions(
                    selected_positions,
                    stop,
                    emit,
                )
            )
            return

        selection = self.history_tree.selection()
        if not selection:
            return
        try:
            processing_id = UUID(selection[0])
        except ValueError as exc:
            self._append_log(f"ID de procesamiento inválido: {exc}")
            return
        self._start_worker(
            lambda stop, emit: self.dispatcher.send_run(
                processing_id,
                stop,
                emit,
            )
        )

    def toggle_auto_send(self) -> None:
        if self.auto_send_enabled:
            self.auto_send_enabled = False
            if self.auto_send_stop_event:
                self.auto_send_stop_event.set()
            self.auto_send_button.configure(
                text="Deteniendo envío automático...",
                state="disabled",
            )
            self.status_text.set(
                "El envío automático se detendrá al terminar la solicitud actual."
            )
            self._history_selected()
            return
        if self.worker and self.worker.is_alive():
            self.status_text.set(
                "Espera a que termine el envío actual antes de activar el automático."
            )
            return
        if self.auto_send_thread and self.auto_send_thread.is_alive():
            self.status_text.set("El envío automático anterior está finalizando.")
            return

        self.refresh_history()
        pending_by_run: dict[UUID, set[int]] = {}
        for processing_id, position_index in self.position_run_refs:
            if (
                processing_id is not None
                and self.run_statuses.get(str(processing_id)) == "parsed"
            ):
                pending_by_run.setdefault(processing_id, set()).add(position_index)

        self.auto_send_queue = queue.Queue()
        for processing_id, indexes in pending_by_run.items():
            self.auto_send_queue.put((processing_id, tuple(sorted(indexes))))

        self.auto_send_stop_event = threading.Event()
        self.auto_send_enabled = True
        self.auto_send_button.configure(
            text="Detener envío automático",
            state="normal",
        )
        self.status_text.set(
            "Envío automático activo: se enviarán las posiciones pendientes "
            "y las nuevas que se detecten."
        )
        self.auto_send_thread = threading.Thread(
            target=self._auto_send_loop,
            args=(self.auto_send_stop_event,),
            name="tracknet-auto-sender",
            daemon=True,
        )
        self.auto_send_thread.start()
        self._update_daily_batch_button(False)
        self._history_selected()

    def _auto_send_loop(self, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            try:
                processing_id, indexes = self.auto_send_queue.get(timeout=0.25)
            except queue.Empty:
                continue
            try:
                if stop_event.is_set():
                    break
                self.dispatcher.send_selected_positions(
                    [(processing_id, index) for index in indexes],
                    stop_event,
                    self.events.put,
                )
            except Exception as exc:
                self.logger.exception(
                    "Falló el envío automático de %s",
                    processing_id,
                )
                self.events.put(
                    {
                        "type": "error",
                        "message": f"Envío automático de {processing_id}: {exc}",
                    }
                )
            finally:
                self.auto_send_queue.task_done()
            self.events.put({"type": "auto_send_refresh"})
        self.events.put({"type": "auto_send_stopped"})

    def _selected_position_refs(self) -> list[tuple[UUID, int]]:
        selected_positions: list[tuple[UUID, int]] = []
        for item_id in self.positions_tree.selection():
            try:
                display_index = int(item_id)
            except ValueError:
                return []
            if not 0 <= display_index < len(self.position_run_refs):
                return []
            processing_id, position_index = self.position_run_refs[display_index]
            if processing_id is None:
                return []
            selected_positions.append((processing_id, position_index))
        return selected_positions

    def retry_selected(self) -> None:
        selection = self.history_tree.selection()
        if not selection:
            return
        try:
            processing_id = UUID(selection[0])
        except ValueError as exc:
            self._append_log(f"ID de procesamiento inválido: {exc}")
            return
        self._start_worker(
            lambda stop, emit: self.dispatcher.retry_run(
                processing_id,
                stop,
                emit,
            )
        )

    def _start_worker(self, operation: Callable) -> None:
        if self.worker and self.worker.is_alive():
            return
        self._clear_attempts()
        for variable in self.stats.values():
            variable.set("0")
        self.stop_event = threading.Event()
        self._set_busy(True)

        def run() -> None:
            try:
                operation(self.stop_event, self.events.put)
            except Exception as exc:
                self.logger.exception("Error no controlado en tarea de interfaz")
                self.events.put({"type": "error", "message": str(exc)})
            finally:
                self.events.put({"type": "worker_done"})

        self.worker = threading.Thread(
            target=run,
            name="tracknet-dispatch-worker",
            daemon=True,
        )
        self.worker.start()

    def stop_processing(self) -> None:
        if self.stop_event is not None:
            self.stop_event.set()
        if self.monitor_stop_event is not None:
            self.monitor_stop_event.set()
        if self.auto_send_enabled:
            self.auto_send_enabled = False
            if self.auto_send_stop_event is not None:
                self.auto_send_stop_event.set()
            self.auto_send_button.configure(
                text="Deteniendo envío automático...",
                state="disabled",
            )
        if (
            self.stop_event is not None
            or self.monitor_stop_event is not None
            or self.auto_send_stop_event is not None
        ):
            self.status_text.set("Deteniendo de forma segura...")
            self._append_log("Solicitud de detención recibida.")

    def _set_busy(self, busy: bool) -> None:
        self._update_monitor_button(busy)
        self._update_daily_batch_button(busy)
        controls_disabled = busy
        self.browse_button.configure(
            state="disabled" if controls_disabled else "normal"
        )
        self.refresh_files_button.configure(
            state="disabled" if controls_disabled else "normal"
        )
        self.stop_button.configure(
            state="normal" if busy or self.monitoring else "disabled"
        )
        if busy:
            self.send_button.configure(state="disabled")
            self.retry_button.configure(state="disabled")
        if busy:
            self.progress.start(12)
        else:
            self.progress.stop()
            self._history_selected()

    def _update_monitor_button(self, busy: bool) -> None:
        selected_paths = {
            self.file_paths[item_id]
            for item_id in self.file_tree.selection()
            if item_id in self.file_paths
        }
        with self.monitored_paths_lock:
            available_paths = (
                selected_paths - self.monitored_paths
                if self.monitoring
                else selected_paths
            )
        self.process_button.configure(
            text="Agregar seleccionados" if self.monitoring else "Iniciar seguimiento",
            state="normal" if available_paths and not busy else "disabled",
        )
        self.reset_cursor_button.configure(
            state=(
                "normal"
                if selected_paths and not busy and not self.monitoring
                else "disabled"
            )
        )

    def _update_daily_batch_button(self, busy: bool) -> None:
        self.daily_batch_button.configure(
            state=(
                "normal"
                if self._selected_daily_log_paths()
                and not busy
                and not self.monitoring
                and not self.auto_send_enabled
                and not (
                    self.auto_send_thread
                    and self.auto_send_thread.is_alive()
                )
                else "disabled"
            )
        )

    def _set_monitoring(self, monitoring: bool) -> None:
        self.monitoring = monitoring
        busy = self.worker is not None and self.worker.is_alive()
        self._update_monitor_button(busy)
        self.browse_button.configure(state="disabled" if busy else "normal")
        self.refresh_files_button.configure(
            state="disabled" if busy else "normal"
        )
        self.stop_button.configure(
            state="normal" if monitoring or busy else "disabled"
        )
        self._update_daily_batch_button(busy)

    def refresh_history(self) -> None:
        try:
            rows = self.dispatcher.database.list_runs()
        except Exception as exc:
            self.logger.exception("No se pudo consultar el historial")
            self._append_log(f"Error al consultar el historial: {exc}")
            return

        selected = self.history_tree.selection()
        selected_id = (
            str(self.active_processing_id)
            if self.active_processing_id
            else selected[0]
            if selected
            else None
        )
        self.run_statuses.clear()
        for item in self.history_tree.get_children():
            self.history_tree.delete(item)
        for row in rows:
            processing_id, started, filename, status, total, sent, confirmed, attempts, error = row
            item_id = str(processing_id)
            self.run_statuses[item_id] = status
            started_text = started.strftime("%Y-%m-%d %H:%M:%S") if started else ""
            self.history_tree.insert(
                "",
                "end",
                iid=item_id,
                values=(
                    item_id[:8],
                    started_text,
                    filename,
                    status,
                    total,
                    sent,
                    confirmed,
                    attempts,
                    error or "",
                ),
            )
        if selected_id and self.history_tree.exists(selected_id):
            self.history_tree.selection_set(selected_id)
        self._history_selected()

    def _history_selected(self, _event=None) -> None:
        selection = self.history_tree.selection()
        if (
            self.worker and self.worker.is_alive()
        ) or self.auto_send_enabled or (
            self.auto_send_thread and self.auto_send_thread.is_alive()
        ):
            self.send_button.configure(state="disabled")
            self.retry_button.configure(state="disabled")
            return
        selected_position_rows = self.positions_tree.selection()
        selected_positions = self._selected_position_refs()
        if selected_position_rows:
            sendable = bool(selected_positions) and all(
                self.run_statuses.get(str(processing_id)) == "parsed"
                for processing_id, _ in selected_positions
            )
            self.send_button.configure(
                state="normal" if sendable else "disabled"
            )
        elif selection:
            values = self.history_tree.item(selection[0], "values")
            self.send_button.configure(
                state="normal" if values and values[3] == "parsed" else "disabled"
            )
        else:
            self.send_button.configure(state="disabled")

        if not selection:
            self.retry_button.configure(state="disabled")
            return
        values = self.history_tree.item(selection[0], "values")
        retryable_statuses = {
            "failed",
            "rejected",
            "partial",
            "cancelled",
            "sending",
            "retrying",
            "storage_failed",
        }
        self.retry_button.configure(
            state=(
                "normal"
                if values
                and values[3] in retryable_statuses
                and not (self.worker and self.worker.is_alive())
                else "disabled"
            )
        )

    def _positions_selected(self, _event=None) -> None:
        self._history_selected()

    def _select_all_positions(self, _event=None) -> str:
        self.positions_tree.selection_set(self.positions_tree.get_children())
        return "break"

    def _poll_events(self) -> None:
        try:
            while True:
                event = self.events.get_nowait()
                self._handle_event(event)
        except queue.Empty:
            pass
        self.root.after(100, self._poll_events)

    def _handle_event(self, event: dict) -> None:
        event_type = event.get("type")
        if event_type == "sftp_reprocess_start":
            self._start_sftp_monitor(event["paths"])
        elif event_type == "sftp_confirm_host_key":
            accepted = messagebox.askyesno(
                "Confirmar clave del servidor SFTP",
                (
                    f"El servidor {event['hostname']} presenta esta huella:\n\n"
                    f"{event['fingerprint']}\n\n"
                    "Compárala con la huella del servidor que muestra WinSCP "
                    "o que confirmó el administrador. ¿Confiar en esta clave "
                    "y guardarla para próximas conexiones?"
                ),
                parent=self.root,
            )
            event["response"].put(accepted)
        elif event_type == "sftp_files":
            selected_paths = {
                self.file_paths[item_id]
                for item_id in self.file_tree.selection()
                if item_id in self.file_paths
            }
            for item in self.file_tree.get_children():
                self.file_tree.delete(item)
            self.file_paths.clear()
            for index, remote_path in enumerate(event["files"]):
                item_id = str(index)
                self.file_paths[item_id] = remote_path
                remote_path_obj = PurePosixPath(remote_path)
                self.file_tree.insert(
                    "",
                    "end",
                    iid=item_id,
                    values=(
                        remote_path_obj.name,
                        remote_path_obj.parent.name,
                        remote_path_obj.suffix or "(sin extensión)",
                    ),
                )
                if remote_path in selected_paths:
                    self.file_tree.selection_add(item_id)
            self.file_status.set(f"{len(event['files'])} logs encontrados en SFTP")
            self.browse_button.configure(state="normal")
            self._file_selected()
        elif event_type == "sftp_list_error":
            self.file_status.set(f"No se pudo listar SFTP: {event['message']}")
            self.browse_button.configure(state="normal")
            self._append_log(f"Error al listar logs SFTP: {event['message']}")
        elif event_type == "sftp_status":
            self.sftp_monitor_status.set(event["message"])
            self.status_text.set(event["message"])
            self._append_log(event["message"])
        elif event_type == "sftp_position":
            try:
                processing_id = UUID(event["processing_id"])
                self.active_processing_id = processing_id
            except ValueError:
                processing_id = None
                self.active_processing_id = None
            payload = event.get("position")
            positions = (
                payload.get("posiciones")
                if isinstance(payload, dict)
                else None
            )
            if not isinstance(positions, list) or any(
                not isinstance(position, dict) for position in positions
            ):
                message = "El evento SFTP no contiene posiciones válidas."
                self.logger.error(message)
                self.status_text.set(message)
                self._append_log(message)
                return
            first_new_position = len(self.positions_rows)
            self.positions_rows.extend(positions)
            new_refs = [
                (processing_id, index) for index in range(len(positions))
            ]
            self.position_run_refs.extend(new_refs)
            if processing_id is not None:
                self.sftp_position_refs.update(
                    (processing_id, index) for index in range(len(positions))
                )
                self.position_item_ids.update(
                    {
                        (processing_id, index): str(first_new_position + index)
                        for index in range(len(positions))
                    }
                )
            if (
                self.auto_send_enabled
                and processing_id is not None
                and not event.get("auto_send")
            ):
                self.auto_send_queue.put(
                    (processing_id, tuple(range(len(positions))))
                )
            self.position_render_offset = first_new_position
            self._render_positions_batch(self.positions_generation)
            self._update_positions_count()
            self.sftp_positions_detected += len(positions)
            self.stats["detectados"].set(str(self.sftp_positions_detected))
            self.stats["procesados"].set(str(self.sftp_positions_detected))
            if event.get("auto_send"):
                self.status_text.set(
                    f"Nueva posición en la línea {event['line_number']}; "
                    "se está enviando automáticamente."
                )
            elif self.auto_send_enabled:
                self.status_text.set(
                    f"Nueva posición en la línea {event['line_number']}; "
                    "agregada a la cola de envío automático."
                )
            else:
                self.status_text.set(
                    f"Nueva posición en la línea {event['line_number']}; "
                    "lista para envío manual."
                )
            if not self.sftp_refresh_pending:
                self.sftp_refresh_pending = True
                self.root.after(300, self._refresh_sftp_history)
        elif event_type == "sftp_line":
            self._add_sftp_line(event)
        elif event_type == "sftp_error":
            self.sftp_monitor_status.set(f"Error: {event['message']}")
            self.status_text.set(f"Error SFTP: {event['message']}")
            self._append_log(f"Error SFTP: {event['message']}")
        elif event_type == "sftp_finished":
            self.monitoring = False
            self._set_monitoring(False)
            self.sftp_monitor_status.set(event["message"])
            self.status_text.set(event["message"])
            self._append_log(event["message"])
        elif event_type == "stage":
            self.status_text.set(event["message"])
            self._append_log(event["message"])
        elif event_type == "parsed":
            processing_id = event.get("processing_id")
            loaded_processing_id = None
            if processing_id:
                try:
                    loaded_processing_id = UUID(processing_id)
                except ValueError:
                    loaded_processing_id = None
            self.active_processing_id = loaded_processing_id
            total = event["total_records"]
            self.stats["detectados"].set(str(total))
            self.stats["procesados"].set(str(total))
            self.stats["enviados"].set(str(event.get("sent_records", 0)))
            self.stats["confirmados"].set(str(event.get("confirmed_records", 0)))
            self._load_positions_async(
                event["output_path"],
                loaded_processing_id,
            )
            self.status_text.set(f"Parser listo: {total:,} posiciones")
            self._append_log(
                f"Parser completado: {total:,} posiciones. "
                f"Resultado: {event['output_path']}"
            )
        elif event_type == "positions_loaded":
            if event["generation"] != self.positions_generation:
                return
            self.positions_rows = event["positions"]
            processing_id = event.get("processing_id")
            self.position_run_refs = [
                (processing_id, index)
                for index in range(len(self.positions_rows))
            ]
            self.position_item_ids = (
                {
                    (processing_id, index): str(index)
                    for index in range(len(self.positions_rows))
                }
                if processing_id is not None
                else {}
            )
            self.sent_position_refs.clear()
            self.sftp_position_refs.clear()
            self.position_count_suffix = (
                "posiciones cargadas · doble clic para ver el detalle completo"
            )
            self.position_render_offset = 0
            self.position_details.clear()
            for item in self.positions_tree.get_children():
                self.positions_tree.delete(item)
            self._update_positions_count()
            self._render_positions_batch(event["generation"])
        elif event_type == "positions_error":
            if event["generation"] == self.positions_generation:
                self.positions_count.set("No se pudieron cargar las posiciones")
                self._append_log(f"Error al visualizar posiciones: {event['message']}")
        elif event_type == "attempt_started":
            self.status_text.set(event["message"])
            self._append_log(event["message"])
        elif event_type == "attempt_result":
            ok_text = (
                "true"
                if event["ok"] is True
                else "false"
                if event["ok"] is False
                else "sin confirmar"
            )
            detail = event["error"] or "API confirmó la operación."
            self.attempts_tree.insert(
                "",
                "end",
                values=(
                    event["position_index"] + 1,
                    event["attempt_number"],
                    event["http_status"] or "—",
                    ok_text,
                    "Confirmado" if event["success"] else "No confirmado",
                    detail,
                ),
            )
            self._append_log(
                f"Respuesta de posición {event['position_index'] + 1}, "
                f"intento {event['attempt_number']}: "
                f"HTTP {event['http_status'] or 'sin respuesta'}, ok={ok_text}. "
                f"{detail}"
            )
        elif event_type == "position_result":
            self.stats["enviados"].set(str(event["sent_records"]))
            self.stats["confirmados"].set(str(event["confirmed_records"]))
            self._mark_position_sent(event)
            self.status_text.set(
                f"Procesadas {event['sent_records']:,}/{event['total_records']:,}; "
                f"confirmadas {event['confirmed_records']:,}"
            )
            if event["status"] != "confirmed":
                self._append_log(event["message"])
        elif event_type == "retry_wait":
            self.status_text.set(event["message"])
            self._append_log(event["message"])
        elif event_type == "finished":
            self.status_text.set(event["message"])
            self._append_log(event["message"])
            if event.get("status") == "parsed":
                self.status_text.set(
                    "Procesamiento terminado; listo para enviar cuando lo indiques."
                )
        elif event_type == "error":
            self.status_text.set(f"Error: {event['message']}")
            self._append_log(f"ERROR: {event['message']}")
        elif event_type == "worker_done":
            self._set_busy(False)
            self.refresh_history()
        elif event_type == "auto_send_refresh":
            self.refresh_history()
        elif event_type == "auto_send_stopped":
            self.auto_send_enabled = False
            self.auto_send_stop_event = None
            self.auto_send_thread = None
            self.auto_send_button.configure(
                text="Activar envío automático",
                state="normal",
            )
            self._update_daily_batch_button(False)
            self._history_selected()
            self.refresh_history()
    def _load_positions_async(
        self,
        output_path: str,
        processing_id: UUID | None = None,
    ) -> None:
        self.positions_generation += 1
        generation = self.positions_generation

        def load() -> None:
            try:
                with Path(output_path).open("r", encoding="utf-8") as handle:
                    payload = json.load(handle)
                positions = payload.get("posiciones") if isinstance(payload, dict) else None
                if not isinstance(positions, list) or any(
                    not isinstance(position, dict) for position in positions
                ):
                    raise ValueError(
                        "El archivo no contiene una lista válida de posiciones."
                    )
                self.events.put(
                    {
                        "type": "positions_loaded",
                        "generation": generation,
                        "positions": positions,
                        "processing_id": processing_id,
                    }
                )
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                self.logger.exception(
                    "No se pudieron cargar posiciones desde %s",
                    output_path,
                )
                self.events.put(
                    {
                        "type": "positions_error",
                        "generation": generation,
                        "message": str(exc),
                    }
                )

        threading.Thread(
            target=load,
            name="tracknet-position-viewer",
            daemon=True,
        ).start()

    def _refresh_sftp_history(self) -> None:
        self.sftp_refresh_pending = False
        self.refresh_history()

    def _update_positions_count(self) -> None:
        pending_count = max(0, len(self.positions_rows) - len(self.sent_position_refs))
        self.positions_count.set(
            f"{pending_count:,} {self.position_count_suffix}"
        )

    def _mark_position_sent(self, event: dict[str, Any]) -> None:
        try:
            processing_id = UUID(event["processing_id"])
            position_index = event["position_index"]
        except (KeyError, TypeError, ValueError):
            return
        if (
            not isinstance(position_index, int)
            or isinstance(position_index, bool)
            or position_index < 0
        ):
            return

        position_ref = (processing_id, position_index)
        if (
            position_ref in self.sent_position_refs
            or position_ref not in self.position_item_ids
        ):
            return

        self.sent_position_refs.add(position_ref)
        item_id = self.position_item_ids.pop(position_ref)
        if self.positions_tree.exists(item_id):
            self.positions_tree.delete(item_id)
        self.position_details.pop(item_id, None)

        for key in ("detectados", "procesados"):
            remaining = int(self.stats[key].get())
            self.stats[key].set(str(max(0, remaining - 1)))
        if position_ref in self.sftp_position_refs:
            self.sftp_positions_detected -= 1
            self.sftp_position_refs.remove(position_ref)
        self._update_positions_count()

    def _render_positions_batch(self, generation: int) -> None:
        if generation != self.positions_generation:
            return
        batch_end = min(self.position_render_offset + 200, len(self.positions_rows))
        for index in range(self.position_render_offset, batch_end):
            position_ref = self.position_run_refs[index]
            if position_ref in self.sent_position_refs:
                continue
            position = self.positions_rows[index]
            viaje = position.get("viaje")
            viaje = viaje if isinstance(viaje, dict) else {}
            puertas = position.get("puertas")
            paneles = position.get("paneles")
            panel = (
                paneles[0]
                if isinstance(paneles, list) and paneles
                else paneles
            )
            texto = panel.get("texto") if isinstance(panel, dict) else None
            values = (
                index + 1,
                self._position_cell(position.get("registro_id")),
                self._position_cell(position.get("fecha_hora_gps")),
                self._position_cell(position.get("latitud")),
                self._position_cell(position.get("longitud")),
                self._position_cell(position.get("velocidad_kmh")),
                self._position_cell(position.get("rumbo_grados")),
                self._position_cell(position.get("consola_serie")),
                self._position_cell(position.get("placa")),
                self._position_cell(viaje.get("viaje_id")),
                self._position_cell(position.get("encendido")),
                self._position_cell(position.get("boton_panico")),
                self._position_cell(position.get("pasajeros_a_bordo")),
                self._position_cell(self._door_passenger_total(puertas, "subidas")),
                self._position_cell(self._door_passenger_total(puertas, "bajadas")),
                self._position_cell(texto),
            )
            item_id = str(index)
            self.position_details[item_id] = position
            self.positions_tree.insert("", "end", iid=item_id, values=values)
        self.position_render_offset = batch_end
        if batch_end < len(self.positions_rows):
            self.root.after(1, self._render_positions_batch, generation)

    def _add_sftp_line(self, event: dict[str, Any]) -> None:
        self.sftp_line_total += 1
        item_id = str(self.sftp_line_total)
        line = event["line"]
        preview = line.replace("\t", " ").replace("\x00", "�")
        if len(preview) > 220:
            preview = f"{preview[:217]}..."
        self.sftp_line_details[item_id] = {
            "remote_path": event["remote_path"],
            "line_number": event["line_number"],
            "status": event["status"],
            "line": line,
        }
        self.sftp_lines_tree.insert(
            "",
            "end",
            iid=item_id,
            values=(
                event["line_number"],
                event["remote_path"],
                event["status"],
                preview,
            ),
        )
        children = list(self.sftp_lines_tree.get_children())
        while len(children) > self.MAX_SFTP_LINE_ROWS:
            oldest_item = children.pop(0)
            self.sftp_lines_tree.delete(oldest_item)
            self.sftp_line_details.pop(oldest_item, None)
        self.sftp_lines_count.set(
            f"{len(children):,} líneas visibles · "
            f"{self.sftp_line_total:,} líneas leídas desde que inició la ventana"
        )
        self.sftp_lines_tree.see(item_id)

    def _show_sftp_line_details(self, _event=None) -> None:
        selection = self.sftp_lines_tree.selection()
        if not selection:
            return
        line_details = self.sftp_line_details.get(selection[0])
        if line_details is None:
            return
        window = tk.Toplevel(self.root)
        window.title(
            f"Línea {line_details['line_number']} · "
            f"{Path(line_details['remote_path']).name}"
        )
        window.geometry("760x500")
        window.transient(self.root)
        body = tk.Frame(window, padx=12, pady=12)
        body.pack(fill="both", expand=True)
        tk.Label(
            body,
            text=(
                f"{line_details['remote_path']} · "
                f"línea {line_details['line_number']} · "
                f"{line_details['status']}"
            ),
            anchor="w",
            justify="left",
            wraplength=720,
        ).pack(fill="x", pady=(0, 8))
        text = tk.Text(body, wrap="none", font=("Consolas", 9))
        vertical = ttk.Scrollbar(body, orient="vertical", command=text.yview)
        horizontal = ttk.Scrollbar(body, orient="horizontal", command=text.xview)
        text.configure(
            yscrollcommand=vertical.set,
            xscrollcommand=horizontal.set,
        )
        text.grid(row=1, column=0, sticky="nsew")
        vertical.grid(row=1, column=1, sticky="ns")
        horizontal.grid(row=2, column=0, sticky="ew")
        body.grid_rowconfigure(1, weight=1)
        body.grid_columnconfigure(0, weight=1)
        text.insert("1.0", line_details["line"])
        text.configure(state="disabled")

    @staticmethod
    def _position_cell(value) -> str:
        if value is None:
            return "—"
        if isinstance(value, bool):
            return "Sí" if value else "No"
        return str(value)

    @staticmethod
    def _door_passenger_total(doors: Any, field: str) -> int:
        if not isinstance(doors, list):
            return 0
        return sum(
            door[field]
            for door in doors
            if isinstance(door, dict)
            and isinstance(door.get(field), int)
            and not isinstance(door.get(field), bool)
        )

    def _show_position_details(self, _event=None) -> None:
        selection = self.positions_tree.selection()
        if not selection:
            return
        position = self.position_details.get(selection[0])
        if position is None:
            return
        window = tk.Toplevel(self.root)
        window.title(f"Detalle de posición {int(selection[0]) + 1}")
        window.geometry("700x560")
        window.transient(self.root)
        body = tk.Frame(window, padx=12, pady=12)
        body.pack(fill="both", expand=True)
        text = tk.Text(body, wrap="none", font=("Consolas", 10))
        vertical = ttk.Scrollbar(body, orient="vertical", command=text.yview)
        horizontal = ttk.Scrollbar(body, orient="horizontal", command=text.xview)
        text.configure(
            yscrollcommand=vertical.set,
            xscrollcommand=horizontal.set,
        )
        text.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        text.insert("1.0", json.dumps(position, ensure_ascii=False, indent=2))
        text.configure(state="disabled")

    def _clear_attempts(self) -> None:
        for item in self.attempts_tree.get_children():
            self.attempts_tree.delete(item)

    def _append_log(self, message: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"{message}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _on_close(self) -> None:
        if (
            self.worker and self.worker.is_alive()
        ) or (
            self.monitor_worker and self.monitor_worker.is_alive()
        ) or (
            self.auto_send_thread and self.auto_send_thread.is_alive()
        ):
            self.stop_processing()
            self.root.after(100, self._wait_for_worker)
        else:
            self.root.destroy()

    def _wait_for_worker(self) -> None:
        if (
            self.worker and self.worker.is_alive()
        ) or (
            self.monitor_worker and self.monitor_worker.is_alive()
        ) or (
            self.auto_send_thread and self.auto_send_thread.is_alive()
        ):
            self.root.after(100, self._wait_for_worker)
        else:
            self.root.destroy()

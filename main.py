import tkinter as tk
from tkinter import messagebox

from api_client import ApiClient
from config import AppConfig, BASE_DIR
from database import Database
from dispatcher import Dispatcher
from interface import DispatcherWindow
from logger import configure_logger


def main() -> None:
    logger = configure_logger(BASE_DIR)
    try:
        config = AppConfig.from_env()
        config.validate()
        database = Database(
            host=config.db_host,
            port=config.db_port,
            dbname=config.db_name,
            user=config.db_user,
            password=config.db_password,
            sslmode=config.db_sslmode,
        )
        api_client = ApiClient(
            config.api_endpoint,
            config.api_timeout_seconds,
            config.api_key,
        )
        dispatcher = Dispatcher(config, database, api_client, logger)
    except Exception as exc:
        logger.exception("No se pudo iniciar el Dispatcher")
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            "No se pudo iniciar TrackNet Dispatcher",
            f"{exc}\n\nRevisa PostgreSQL, .env y el parser configurado.",
            parent=root,
        )
        root.destroy()
        return

    root = tk.Tk()
    DispatcherWindow(root, dispatcher, logger)
    root.mainloop()


if __name__ == "__main__":
    main()

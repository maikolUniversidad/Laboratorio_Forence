"""
Scheduler de extracciones con APScheduler.
Soporta cron expressions completas y registro en base de datos.
"""

import json
import logging
from datetime import datetime, timezone
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

logger = logging.getLogger(__name__)

# Programaciones por defecto (cron: min hora dia mes día_semana)
PROGRAMACIONES_DEFAULT = [
    {
        "nombre": "diaria_licitaciones",
        "cron_expresion": "0 6 * * *",     # 6:00 AM todos los días
        "fuente": "datos.gov.co",
        "keywords": ["licitaciones", "secop", "contratacion publica"],
    },
    {
        "nombre": "semanal_forense",
        "cron_expresion": "0 8 * * 1",     # Lunes 8:00 AM
        "fuente": "datos.gov.co",
        "keywords": ["laboratorio forense", "criminalistica", "peritos", "medicina legal"],
    },
    {
        "nombre": "quincenal_completa",
        "cron_expresion": "0 2 1,15 * *",  # Días 1 y 15 a las 2:00 AM
        "fuente": "datos.gov.co",
        "keywords": None,  # usa todos los términos
    },
    {
        "nombre": "diaria_secop2",
        "cron_expresion": "0 7 * * *",     # 7:00 AM — incremental SECOP II
        "fuente": "colombiacompra.gov.co",
        "keywords": None,
    },
    {
        "nombre": "semanal_contraloria",
        "cron_expresion": "0 9 * * 3",     # Miércoles 9:00 AM
        "fuente": "contraloria.gov.co",
        "keywords": None,
    },
    {
        "nombre": "quincenal_registraduria",
        "cron_expresion": "0 3 8,22 * *",  # Días 8 y 22 a las 3:00 AM
        "fuente": "registraduria.gov.co",
        "keywords": None,
    },
    {
        "nombre": "semanal_sgr",
        "cron_expresion": "0 5 * * 2",     # Martes 5:00 AM — SGR Tier 1
        "fuente": "sgr.gov.co",
        "keywords": None,
    },
    {
        "nombre": "semanal_suifp",
        "cron_expresion": "0 4 * * 4",     # Jueves 4:00 AM — SUIFP/MapaInversiones
        "fuente": "suifp.dnp.gov.co",
        "keywords": None,
    },
    {
        "nombre": "mensual_cuipo",
        "cron_expresion": "0 1 5 * *",     # Día 5 de cada mes 1:00 AM — CUIPO/PGN
        "fuente": "minhacienda.gov.co",
        "keywords": None,
    },
]


class JobRunner:
    def __init__(self, db_manager):
        self.db = db_manager
        # MemoryJobStore evita el problema de serialización de métodos de instancia
        self._scheduler = BackgroundScheduler(timezone="America/Bogota")

    def iniciar(self):
        self._scheduler.start()
        logger.info("Scheduler APScheduler iniciado (zona horaria: America/Bogota)")
        self._cargar_programaciones_default()

    def detener(self):
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)

    def _cargar_programaciones_default(self):
        for prog in PROGRAMACIONES_DEFAULT:
            try:
                if not self._scheduler.get_job(prog["nombre"]):
                    self.agregar_programacion(**prog)
                    logger.info(f"Programación registrada: {prog['nombre']}")
            except Exception as e:
                logger.warning(f"No se pudo cargar programación {prog['nombre']}: {e}")

    def _ejecutar_extraccion(self, fuente: str, keywords: Optional[list]):
        logger.info(f"[Scheduler] Iniciando extracción: {fuente}")
        try:
            if fuente == "colombiacompra.gov.co":
                from ..scrapers.secop_scraper import SecopScraper
                scraper = SecopScraper(self.db)
                stats = scraper.ejecutar_extraccion_completa(incremental=True)
            elif fuente == "contraloria.gov.co":
                from ..scrapers.contraloria_scraper import ContraloriaScraper
                scraper = ContraloriaScraper(self.db)
                stats = scraper.ejecutar_extraccion_completa()
            elif fuente == "registraduria.gov.co":
                from ..scrapers.registraduria_scraper import RegistraduriaScraper
                scraper = RegistraduriaScraper(self.db)
                stats = scraper.ejecutar_extraccion_completa()
            elif fuente == "sgr.gov.co":
                from ..scrapers.sgr_scraper import SgrScraper
                scraper = SgrScraper(self.db)
                stats = scraper.ejecutar_extraccion_completa(tiers=[1], vigencia_actual=True)
            elif fuente == "suifp.dnp.gov.co":
                from ..scrapers.suifp_scraper import SuifpScraper
                scraper = SuifpScraper(self.db)
                stats = scraper.ejecutar_extraccion_completa(tiers=[1], vigencia_actual=True)
            elif fuente == "minhacienda.gov.co":
                from ..scrapers.cuipo_scraper import CuipoScraper
                scraper = CuipoScraper(self.db)
                stats = scraper.ejecutar_extraccion_completa(tiers=[1, 2], periodo_actual=True)
            else:
                from ..scrapers.datos_gov_scraper import DatosGovScraper
                scraper = DatosGovScraper(self.db, headless=True)
                stats = scraper.ejecutar_extraccion_completa(keywords)
            logger.info(f"[Scheduler] Extracción completada: {stats}")
        except Exception as e:
            logger.error(f"[Scheduler] Error en extracción: {e}")

    def agregar_programacion(
        self,
        nombre: str,
        cron_expresion: str,
        fuente: str = "datos.gov.co",
        keywords: Optional[list] = None,
    ):
        partes = cron_expresion.strip().split()
        if len(partes) != 5:
            raise ValueError(f"Expresión cron inválida: '{cron_expresion}' (necesita 5 campos)")

        minute, hour, day, month, day_of_week = partes
        trigger = CronTrigger(
            minute=minute,
            hour=hour,
            day=day,
            month=month,
            day_of_week=day_of_week,
            timezone="America/Bogota",
        )
        self._scheduler.add_job(
            func=self._ejecutar_extraccion,
            trigger=trigger,
            id=nombre,
            name=nombre,
            args=[fuente, keywords],
            replace_existing=True,
            misfire_grace_time=3600,  # 1 hora de gracia si el servidor estuvo caído
        )

        # Registrar en BD
        from ..api.database import get_connection
        with get_connection() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO programaciones
                   (nombre, cron_expresion, fuente, keywords, activa)
                   VALUES (?, ?, ?, ?, 1)""",
                (nombre, cron_expresion, fuente, json.dumps(keywords or []))
            )

    def eliminar_programacion(self, nombre: str):
        try:
            self._scheduler.remove_job(nombre)
        except Exception:
            pass
        from ..api.database import get_connection
        with get_connection() as conn:
            conn.execute("UPDATE programaciones SET activa=0 WHERE nombre=?", (nombre,))

    def listar_programaciones(self) -> list[dict]:
        jobs = []
        for job in self._scheduler.get_jobs():
            next_run = job.next_run_time
            jobs.append({
                "nombre": job.id,
                "descripcion": job.name,
                "proxima_ejecucion": next_run.isoformat() if next_run else None,
                "activa": True,
            })
        return jobs

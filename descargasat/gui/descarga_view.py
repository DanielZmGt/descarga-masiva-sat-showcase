"""Vista de descarga: calendario, atajos, tamaño de lote, bitácora y contadores."""
from __future__ import annotations

import logging
import queue
from datetime import datetime, date
from pathlib import Path

from tkinter import ttk, messagebox

import ttkbootstrap as tb
from ttkbootstrap.widgets.scrolled import ScrolledText

from descargasat import config
from descargasat.dominio import EspecTrabajo, Periodo, EventoProgreso
from descargasat.engine.orquestador import Orquestador
from descargasat.engine.worker import TrabajadorDescarga
from descargasat.sat import cliente_php, fabrica
from descargasat.credentials import registro
from descargasat.storage import db
from descargasat.storage.repositorio import Repositorio

_LOTES = {"Todo de una vez": None, "Anual (recomendado)": "anio",
          "Mensual": "mes", "Semanal": "semana", "Diario": "dia"}

log = logging.getLogger("descargasat.gui")


class VistaDescarga(ttk.Frame):
    def __init__(self, master, repo, ruta_db, raiz_datos):
        super().__init__(master)
        self.repo = repo
        self.ruta_db = ruta_db
        self.raiz = Path(raiz_datos)
        self.cola: queue.Queue = queue.Queue()
        self.worker: TrabajadorDescarga | None = None
        self.rfc_actual = None
        self.inicio_t = None
        self._construir()

    def _construir(self):
        f = ttk.Frame(self); f.pack(fill="x", padx=8, pady=6)
        ttk.Label(f, text="FIEL (RFC):").grid(row=0, column=0, sticky="w")
        self.rfc = ttk.Combobox(f, values=[r["rfc"] for r in self.repo.listar_fiel()], width=22)
        self.rfc.grid(row=0, column=1, sticky="w")
        ttk.Label(f, text="Contraseña .key:").grid(row=0, column=2, sticky="e", padx=(12, 2))
        self.password = ttk.Entry(f, show="*", width=18); self.password.grid(row=0, column=3, sticky="w")

        ttk.Label(f, text="Inicio:").grid(row=1, column=0, sticky="w", pady=4)
        self.inicio = tb.DateEntry(f, dateformat="%Y-%m-%d"); self.inicio.grid(row=1, column=1, sticky="w")
        ttk.Label(f, text="Fin:").grid(row=1, column=2, sticky="e", padx=(12, 2))
        self.fin = tb.DateEntry(f, dateformat="%Y-%m-%d"); self.fin.grid(row=1, column=3, sticky="w")

        a = ttk.Frame(self); a.pack(fill="x", padx=8)
        ttk.Button(a, text="Este año", command=self._este_anio).pack(side="left")
        ttk.Button(a, text="Todo (2021–hoy)", command=self._todo).pack(side="left", padx=4)
        ttk.Label(a, text="Año:").pack(side="left", padx=(12, 2))
        self.anio = ttk.Combobox(a, width=6, values=[str(y) for y in range(2021, date.today().year + 1)])
        self.anio.pack(side="left"); self.anio.bind("<<ComboboxSelected>>", self._set_anio)
        ttk.Label(a, text="Tamaño de lote:").pack(side="left", padx=(12, 2))
        self.lote = ttk.Combobox(a, width=20, state="readonly", values=list(_LOTES))
        self.lote.set("Anual (recomendado)"); self.lote.pack(side="left")

        m = ttk.Frame(self); m.pack(fill="x", padx=8, pady=(4, 0))
        ttk.Label(m, text="Motor:").pack(side="left", padx=(0, 2))
        self.motor = ttk.Combobox(m, width=30, state="readonly", values=list(fabrica.MOTORES))
        self.motor.set(fabrica.MOTOR_POR_DEFECTO); self.motor.pack(side="left")
        estado_php = "disponible" if cliente_php.disponible() else "no disponible"
        ttk.Label(m, text=f"(phpcfdi: {estado_php})").pack(side="left", padx=6)

        b = ttk.Frame(self); b.pack(fill="x", padx=8, pady=6)
        # NOTE: bootstyle requires tb.Button, not ttk.Button
        self.btn = tb.Button(b, text="Iniciar descarga", command=self._iniciar, bootstyle="primary")
        self.btn.pack(side="left")
        self.btn_cancel = ttk.Button(b, text="Cancelar", command=self._cancelar, state="disabled")
        self.btn_cancel.pack(side="left", padx=6)
        self.barra = ttk.Progressbar(b, mode="determinate", length=180); self.barra.pack(side="left", padx=12)

        c = ttk.Frame(self); c.pack(fill="x", padx=8)
        self.lbl = {}
        for k, t in [("inventariado", "Inventariados"), ("con_xml", "Con XML"),
                     ("paquetes", "Paquetes"), ("tiempo", "Tiempo")]:
            ttk.Label(c, text=t + ":").pack(side="left", padx=(8, 2))
            self.lbl[k] = ttk.Label(c, text="0", width=9, anchor="w"); self.lbl[k].pack(side="left")

        self.log = ScrolledText(self, height=14, autohide=True); self.log.pack(fill="both", expand=True, padx=8, pady=6)

    # --- atajos ---
    def _hoy(self): return date.today()
    def _este_anio(self):
        self.inicio.set_date(date(self._hoy().year, 1, 1)); self.fin.set_date(self._hoy())
    def _todo(self):
        self.inicio.set_date(date(2021, 1, 1)); self.fin.set_date(self._hoy())
    def _set_anio(self, _e=None):
        y = int(self.anio.get()); fin = date(y, 12, 31)
        if y == self._hoy().year: fin = self._hoy()
        self.inicio.set_date(date(y, 1, 1)); self.fin.set_date(fin)

    def _confirmar_sin_encimar(self, rfc) -> bool:
        """Avisa si ya hay solicitudes en proceso con el SAT.

        El SAT pide mandar una a la vez y esperar respuesta antes de generar
        otra: encimarlas es lo que satura el servicio y alarga las esperas de
        todos. No se bloquea —un folio atorado dejaría la app inservible— pero
        el usuario decide con el dato enfrente.
        """
        try:
            en_vuelo = self.repo.solicitudes_en_vuelo(rfc, config.REUSO_FOLIO_H)
        except Exception:  # noqa: BLE001 — el aviso nunca debe impedir trabajar
            return True
        if not en_vuelo:
            return True

        detalle = "\n".join(
            f"  · {r['folio_sat'][:8]}  {r['tipo_info']} {r['servicio']}/{r['direccion']}  "
            f"{r['fecha_inicio'][:10]}..{r['fecha_fin'][:10]}"
            for r in en_vuelo[:6])
        mas = f"\n  … y {len(en_vuelo) - 6} más" if len(en_vuelo) > 6 else ""
        return messagebox.askyesno("Ya hay solicitudes en proceso", (
            f"El SAT todavía no termina {len(en_vuelo)} solicitud(es) de este RFC:\n\n"
            f"{detalle}{mas}\n\n"
            "El SAT pide mandar una solicitud a la vez y esperar su respuesta: "
            "encimarlas satura el servicio y alarga las esperas.\n\n"
            "¿Iniciar otra de todos modos?"), icon="warning", default="no")

    def _iniciar(self):
        try:
            rfc = self.rfc.get().strip()
            ini = datetime.combine(self.inicio.get_date(), datetime.min.time())
            fin = datetime.combine(self.fin.get_date(), datetime.max.time().replace(microsecond=0))
            periodo = Periodo(ini, fin)
            signer = registro.signer_de_fiel(self.repo, rfc, self.password.get() or None)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Datos inválidos", str(exc)); return

        if not self._confirmar_sin_encimar(rfc):
            return

        granularidad = _LOTES[self.lote.get()]
        espec = EspecTrabajo(rfc=rfc, periodo=periodo, granularidad=granularidad)
        metodo = "ejecutar" if granularidad is None else "ejecutar_en_lotes"

        modo = fabrica.MOTORES.get(self.motor.get(), "auto")
        pw = self.password.get() or None

        def crear_orq():
            repo = Repositorio(db.conectar(self.ruta_db))
            emitir = lambda e: self.cola.put(e)   # noqa: E731
            cli = fabrica.crear_cliente(modo, repo, rfc, signer, pw, emitir=emitir)
            log.info("motor de descarga: %s (%s)", modo, type(cli).__name__)
            return Orquestador(cli, repo, self.raiz)

        self.rfc_actual = rfc
        self.inicio_t = datetime.now()
        self.worker = TrabajadorDescarga(crear_orq, espec, self.cola, metodo=metodo)
        self.worker.start()
        self.btn.config(state="disabled"); self.btn_cancel.config(state="normal")
        self._escribir(f"Iniciando descarga {rfc} {periodo.inicio.date()}..{periodo.fin.date()} "
                       f"(lote: {self.lote.get()})")
        self.after(100, self._bombear)
        self.after(1500, self._refrescar_contadores)

    def _cancelar(self):
        if self.worker:
            self.worker.cancelar(); self._escribir("Cancelando…")

    def _escribir(self, txt, nivel=logging.INFO):
        self.log.insert("end", txt + "\n"); self.log.see("end")
        log.log(nivel, txt)   # espeja el panel a la bitácora persistente

    def _bombear(self):
        fase_final = None
        try:
            while True:
                ev: EventoProgreso = self.cola.get_nowait()
                nivel = logging.ERROR if ev.fase == "error" else (
                    logging.WARNING if ev.fase == "reintento" else logging.INFO)
                self._escribir("· " + ev.mensaje, nivel)
                if ev.fase in ("fin", "error"):
                    fase_final = ev
                    break
        except queue.Empty:
            pass
        if fase_final is not None:
            self.btn.config(state="normal"); self.btn_cancel.config(state="disabled")
            self._refrescar_contadores()
            if fase_final.fase == "error":
                if fase_final.detalle:
                    # Traceback completo al panel para diagnóstico inmediato.
                    self._escribir(fase_final.detalle.rstrip(), logging.ERROR)
                messagebox.showerror("Descarga", (
                    f"{fase_final.mensaje}\n\n"
                    "El detalle completo quedó en la bitácora (abajo) y en el archivo "
                    "descargasat.log dentro de tu carpeta DescargaSAT."))
            else:
                messagebox.showinfo("Descarga", "Descarga terminada")
            return
        self.after(100, self._bombear)

    def _refrescar_contadores(self):
        if not self.rfc_actual:
            return
        try:
            c = self.repo.conteos(self.rfc_actual)
            self.lbl["inventariado"].config(text=f"{c['inventariado']:,}")
            self.lbl["con_xml"].config(text=f"{c['con_xml']:,}")
            self.lbl["paquetes"].config(text=f"{c['paquetes']:,}")
            if c["inventariado"]:
                self.barra["value"] = 100 * c["con_xml"] / c["inventariado"]
            if self.inicio_t:
                seg = int((datetime.now() - self.inicio_t).total_seconds())
                self.lbl["tiempo"].config(text=f"{seg // 60}:{seg % 60:02d}")
        except Exception:  # noqa: BLE001 — refresco best-effort
            pass
        if self.worker and self.worker.is_alive():
            self.after(2000, self._refrescar_contadores)

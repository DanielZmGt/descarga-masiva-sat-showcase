import io
import zipfile
from datetime import datetime

from descargasat.storage import db
from descargasat.storage.repositorio import Repositorio
from descargasat.engine.orquestador import Orquestador
from descargasat.dominio import (EspecTrabajo, Periodo, Servicio, Direccion,
                                 Estado, ResultadoEstado)


def zip_metadata(uuids):
    head = ("Uuid~RfcEmisor~NombreEmisor~RfcReceptor~NombreReceptor~RfcPac~"
            "FechaEmision~FechaCertificacionSat~Monto~EfectoComprobante~Estatus~FechaCancelacion")
    filas = [head] + [
        f"{u}~AAA010101AAA~E~BBB020202BBB~R~PAC900909PAC~2024-01-10T10:00:00~"
        f"2024-01-10T10:05:00~100.00~I~Vigente~" for u in uuids]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("meta.txt", "\n".join(filas))
    return buf.getvalue()


def zip_xml(uuids):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for u in uuids:
            z.writestr(f"{u}.xml", "<cfdi/>")
    return buf.getvalue()


class FakeCliente:
    """Devuelve 2 comprobantes para CFDI emitidas; vacío para todo lo demás."""
    def __init__(self):
        self.uuids = ["11111111-1111-1111-1111-111111111111",
                      "22222222-2222-2222-2222-222222222222"]
        self.solicitudes = []   # registra (tipo_info, estado) de cada solicitud

    def solicitar(self, servicio, direccion, periodo, tipo_info, estado, rfc):
        self.solicitudes.append((tipo_info, estado))
        hay = servicio is Servicio.CFDI and direccion is Direccion.EMITIDAS
        return f"{tipo_info.value}:{'hay' if hay else 'vacio'}"

    def verificar(self, servicio, folio):
        if folio.endswith("vacio"):
            return ResultadoEstado(estado=3, cod="5004", num_cfdis=0, paquetes=())
        return ResultadoEstado(estado=3, cod="5000", num_cfdis=2, paquetes=("P1",))

    def descargar(self, servicio, id_paquete):
        raise AssertionError("se sobreescribe en el test")


def test_pipeline_completo(tmp_path):
    con = db.conectar(tmp_path / "d.sqlite"); db.crear_esquema(con)
    repo = Repositorio(con)
    repo.guardar_fiel("RFC", "R", "c.cer", "k.key", 0, None)

    cli = FakeCliente()
    contenidos = iter([zip_metadata(cli.uuids), zip_xml(cli.uuids)])
    cli.descargar = lambda servicio, idp: next(contenidos)

    orq = Orquestador(cli, repo, raiz=tmp_path / "datos",
                      emitir=lambda e: None, dormir=lambda s: None)
    espec = EspecTrabajo(rfc="RFC",
                         periodo=Periodo(datetime(2024, 1, 1), datetime(2024, 1, 31, 23, 59, 59)),
                         servicios=(Servicio.CFDI,), direcciones=(Direccion.EMITIDAS,),
                         estado=Estado.TODOS)
    tid = orq.ejecutar(espec)

    c = orq.conciliacion_periodo("RFC", Servicio.CFDI, Direccion.EMITIDAS, espec.periodo)
    assert c.esperados == 2 and c.completo
    assert tid >= 1

    # El SAT no permite XML de cancelados: metadata se pide Todos, XML se pide Vigente
    from descargasat.dominio import TipoInfo
    xml_estados = [e for (t, e) in cli.solicitudes if t is TipoInfo.XML]
    meta_estados = [e for (t, e) in cli.solicitudes if t is TipoInfo.METADATA]
    assert xml_estados and all(e is Estado.VIGENTE for e in xml_estados)
    assert meta_estados and all(e is Estado.TODOS for e in meta_estados)


def test_xml_omite_periodo_ya_completo(tmp_path):
    from descargasat.dominio import TipoInfo
    con = db.conectar(tmp_path / "d.sqlite"); db.crear_esquema(con)
    repo = Repositorio(con); repo.guardar_fiel("RFC", "R", "c", "k", 0, None)
    per = Periodo(datetime(2024, 1, 1), datetime(2024, 1, 31, 23, 59, 59))
    repo.insertar_metadata("RFC", Servicio.CFDI, Direccion.EMITIDAS,
                           [{"uuid": "U1", "fecha_emision": "2024-01-10 10:00:00", "estatus": "1"}])
    tid = repo.crear_trabajo("RFC", per, "Todos")
    sid = repo.crear_solicitud(tid, Servicio.CFDI, Direccion.EMITIDAS, TipoInfo.XML, per)
    pid = repo.crear_paquete(sid, "P", "p.zip", 1)
    repo.marcar_xml_presente("RFC", Direccion.EMITIDAS, ["U1"], pid)

    class CliQueFalla:
        def solicitar(self, *a, **k): raise AssertionError("no debe solicitar; ya está completo")
        def verificar(self, *a, **k): raise AssertionError
        def descargar(self, *a, **k): raise AssertionError

    orq = Orquestador(CliQueFalla(), repo, tmp_path / "datos", dormir=lambda s: None)
    espec = EspecTrabajo(rfc="RFC", periodo=per, servicios=(Servicio.CFDI,),
                         direcciones=(Direccion.EMITIDAS,))
    orq._xml(tid, espec, Servicio.CFDI, Direccion.EMITIDAS, per)  # no debe lanzar (omite)


def test_ejecutar_en_lotes_divide_por_anio(tmp_path):
    con = db.conectar(tmp_path / "d.sqlite"); db.crear_esquema(con)
    repo = Repositorio(con); repo.guardar_fiel("RFC", "R", "c", "k", 0, None)

    class CliVacio:
        def solicitar(self, *a, **k): return "f:vacio"
        def verificar(self, *a, **k):
            return ResultadoEstado(estado=3, cod="5004", num_cfdis=0, paquetes=())
        def descargar(self, *a, **k): return b""

    eventos = []
    orq = Orquestador(CliVacio(), repo, tmp_path / "datos",
                      emitir=lambda e: eventos.append(e), dormir=lambda s: None)
    espec = EspecTrabajo(rfc="RFC",
                         periodo=Periodo(datetime(2024, 1, 1), datetime(2025, 12, 31, 23, 59, 59)),
                         servicios=(Servicio.CFDI,), direcciones=(Direccion.EMITIDAS,),
                         granularidad="anio")
    orq.ejecutar_en_lotes(espec)
    # 2 lotes (2024, 2025) -> 2 trabajos creados
    assert repo.con.execute("SELECT COUNT(*) FROM trabajo").fetchone()[0] == 2
    assert any("Lote" in e.mensaje for e in eventos)


def test_poll_emite_latidos(tmp_path):
    con = db.conectar(tmp_path / "d.sqlite"); db.crear_esquema(con)
    repo = Repositorio(con)

    class CliLento:
        def __init__(self): self.n = 0
        def verificar(self, servicio, folio):
            self.n += 1
            estado = 2 if self.n == 1 else 3   # en proceso, luego terminada
            return ResultadoEstado(estado=estado, cod="5000", num_cfdis=0, paquetes=())

    eventos = []
    orq = Orquestador(CliLento(), repo, tmp_path / "datos",
                      emitir=lambda e: eventos.append(e), dormir=lambda s: None)
    orq._poll(Servicio.CFDI, "FOLIO123")
    assert any(e.fase == "espera" for e in eventos)


def test_poll_reintenta_error_de_red_transitorio(tmp_path):
    """Un fallo de red durante la verificación se reintenta, no aborta el trabajo."""
    import requests
    con = db.conectar(tmp_path / "d.sqlite"); db.crear_esquema(con)
    repo = Repositorio(con)

    class CliInestable:
        def __init__(self): self.n = 0
        def verificar(self, servicio, folio):
            self.n += 1
            if self.n < 3:   # falla las 2 primeras veces por red
                raise requests.exceptions.ConnectionError("conexión reiniciada")
            return ResultadoEstado(estado=3, cod="5000", num_cfdis=0, paquetes=())

    eventos = []
    cli = CliInestable()
    orq = Orquestador(cli, repo, tmp_path / "datos",
                      emitir=lambda e: eventos.append(e), dormir=lambda s: None)
    res = orq._poll(Servicio.CFDI, "FOLIO123")
    assert res.estado == 3
    assert cli.n == 3                                   # 2 fallos + 1 éxito
    assert any(e.fase == "reintento" for e in eventos)  # se avisó del reintento


def test_reintenta_error_transitorio_del_sat(tmp_path):
    """Un CodEstatus=404 ('Error no controlado') es un fallo del SAT: se reintenta."""
    from descargasat.sat import errores
    con = db.conectar(tmp_path / "d.sqlite"); db.crear_esquema(con)
    repo = Repositorio(con); repo.guardar_fiel("RFC", "R", "c", "k", 0, None)

    class Cli404:
        def __init__(self): self.n = 0
        def solicitar(self, *a, **k):
            self.n += 1
            if self.n < 3:   # el SAT falla las 2 primeras veces
                raise errores.ErrorTransitorioSAT(
                    "Solicitud rechazada (CodEstatus=404): Error no controlado.")
            return "f:vacio"
        def verificar(self, *a, **k):
            return ResultadoEstado(estado=3, cod="5004", num_cfdis=0, paquetes=())
        def descargar(self, *a, **k): return b""

    eventos = []
    cli = Cli404()
    orq = Orquestador(cli, repo, tmp_path / "datos",
                      emitir=lambda e: eventos.append(e), dormir=lambda s: None)
    espec = EspecTrabajo(rfc="RFC",
                         periodo=Periodo(datetime(2024, 1, 1), datetime(2024, 1, 31, 23, 59, 59)),
                         servicios=(Servicio.CFDI,), direcciones=(Direccion.EMITIDAS,))
    orq.ejecutar(espec)                 # no debe abortar el lote
    assert cli.n >= 3                   # 2 fallos + 1 éxito

    avisos = [e.mensaje for e in eventos if e.fase == "reintento"]
    assert avisos, "debió avisar del reintento"
    # se distingue de un problema de conexión: no debe decir 'fallo de red'
    assert "SAT" in avisos[0] and "fallo de red" not in avisos[0]


def test_error_transitorio_propaga_tras_agotar_reintentos(tmp_path):
    import pytest
    from descargasat import config
    from descargasat.sat import errores
    con = db.conectar(tmp_path / "d.sqlite"); db.crear_esquema(con)
    repo = Repositorio(con); repo.guardar_fiel("RFC", "R", "c", "k", 0, None)

    class CliSiempre404:
        def __init__(self): self.n = 0
        def solicitar(self, *a, **k):
            self.n += 1
            raise errores.ErrorTransitorioSAT("Solicitud rechazada (CodEstatus=404): x")
        def verificar(self, *a, **k): raise AssertionError("no debió llegar aquí")
        def descargar(self, *a, **k): raise AssertionError

    cli = CliSiempre404()
    orq = Orquestador(cli, repo, tmp_path / "datos", dormir=lambda s: None)
    espec = EspecTrabajo(rfc="RFC",
                         periodo=Periodo(datetime(2024, 1, 1), datetime(2024, 1, 31, 23, 59, 59)),
                         servicios=(Servicio.CFDI,), direcciones=(Direccion.EMITIDAS,))
    tid = repo.crear_trabajo("RFC", espec.periodo, "Todos")
    with pytest.raises(errores.ErrorTransitorioSAT):
        orq._metadata(tid, espec, Servicio.CFDI, Direccion.EMITIDAS, espec.periodo)
    assert cli.n == config.REINTENTOS_MAX + 1   # intento inicial + reintentos


def test_poll_acota_estado_desconocido(tmp_path):
    """Un fallo del SAT durante la verificación (estado 0) no debe girar para siempre."""
    import pytest
    from descargasat import config
    from descargasat.sat import errores
    con = db.conectar(tmp_path / "d.sqlite"); db.crear_esquema(con)
    repo = Repositorio(con)

    class CliRoto:
        def __init__(self): self.n = 0
        def verificar(self, servicio, folio):
            self.n += 1
            return ResultadoEstado(estado=0, cod="404", num_cfdis=0, paquetes=(),
                                   mensaje="Error no controlado.")

    cli = CliRoto()
    orq = Orquestador(cli, repo, tmp_path / "datos", dormir=lambda s: None)
    with pytest.raises(errores.ErrorTransitorioSAT):
        orq._poll(Servicio.CFDI, "FOLIO123")
    assert cli.n == config.REINTENTOS_MAX + 1


def test_poll_estado_desconocido_intermitente_no_aborta(tmp_path):
    """Un estado válido reinicia el contador: un bache aislado no tumba la espera."""
    con = db.conectar(tmp_path / "d.sqlite"); db.crear_esquema(con)
    repo = Repositorio(con)

    secuencia = [0, 0, 0, 0, 2, 0, 0, 0, 0, 3]

    class CliIntermitente:
        def __init__(self): self.n = 0
        def verificar(self, servicio, folio):
            estado = secuencia[self.n]; self.n += 1
            return ResultadoEstado(estado=estado, cod="5000", num_cfdis=0, paquetes=())

    cli = CliIntermitente()
    orq = Orquestador(cli, repo, tmp_path / "datos", dormir=lambda s: None)
    res = orq._poll(Servicio.CFDI, "FOLIO123")
    assert res.estado == 3
    assert cli.n == len(secuencia)


def _repo_con_fiel(tmp_path):
    con = db.conectar(tmp_path / "d.sqlite"); db.crear_esquema(con)
    repo = Repositorio(con); repo.guardar_fiel("RFC", "R", "c", "k", 0, None)
    return repo


def _pendiente(repo, periodo, folio="FOLIO-VIEJO", tipo_info=None, horas=0,
               estado_solicitado="Todos", estado_sat=None):
    """Deja en la base una solicitud con folio del SAT, como si la app se hubiera cerrado."""
    from descargasat.dominio import TipoInfo
    tipo_info = tipo_info or TipoInfo.METADATA
    tid = repo.crear_trabajo("RFC", periodo, estado_solicitado)
    sid = repo.crear_solicitud(tid, Servicio.CFDI, Direccion.EMITIDAS, tipo_info, periodo)
    repo.con.execute(
        "UPDATE solicitud SET folio_sat=?, estado_sat=?, "
        "creado_en=datetime('now', ?) WHERE id=?",
        (folio, estado_sat, f"-{horas} hours", sid))
    repo.con.commit()
    return tid, sid


class CliVacio:
    """Contesta 5004 (sin información) para terminar rápido."""
    def __init__(self): self.solicitudes = 0; self.folios_verificados = []
    def solicitar(self, *a, **k):
        self.solicitudes += 1
        return f"FOLIO-NUEVO-{self.solicitudes}"
    def verificar(self, servicio, folio):
        self.folios_verificados.append(folio)
        return ResultadoEstado(estado=3, cod="5004", num_cfdis=0, paquetes=())
    def descargar(self, *a, **k): return b""


def test_retoma_folio_pendiente_sin_volver_a_solicitar(tmp_path):
    """Si quedó un folio aceptado por el SAT, se retoma en vez de gastar otra solicitud."""
    repo = _repo_con_fiel(tmp_path)
    per = Periodo(datetime(2024, 1, 1), datetime(2024, 12, 31, 23, 59, 59))
    _pendiente(repo, per, folio="FOLIO-PENDIENTE")

    cli = CliVacio()
    eventos = []
    orq = Orquestador(cli, repo, tmp_path / "datos",
                      emitir=lambda e: eventos.append(e), dormir=lambda s: None)
    espec = EspecTrabajo(rfc="RFC", periodo=per, servicios=(Servicio.CFDI,),
                         direcciones=(Direccion.EMITIDAS,), estado=Estado.TODOS)
    tid = repo.crear_trabajo("RFC", per, "Todos")
    orq._metadata(tid, espec, Servicio.CFDI, Direccion.EMITIDAS, per)

    assert cli.solicitudes == 0, "no debió pedir de nuevo: había folio pendiente"
    assert "FOLIO-PENDIENTE" in cli.folios_verificados
    assert any("retomando" in e.mensaje.lower() for e in eventos)


def test_no_retoma_folio_demasiado_viejo(tmp_path):
    """Pasadas las horas de reúso el paquete ya no existe en el SAT: se pide de nuevo."""
    from descargasat import config
    repo = _repo_con_fiel(tmp_path)
    per = Periodo(datetime(2024, 1, 1), datetime(2024, 12, 31, 23, 59, 59))
    _pendiente(repo, per, folio="FOLIO-CADUCO", horas=config.REUSO_FOLIO_H + 1)

    cli = CliVacio()
    orq = Orquestador(cli, repo, tmp_path / "datos", dormir=lambda s: None)
    espec = EspecTrabajo(rfc="RFC", periodo=per, servicios=(Servicio.CFDI,),
                         direcciones=(Direccion.EMITIDAS,), estado=Estado.TODOS)
    tid = repo.crear_trabajo("RFC", per, "Todos")
    orq._metadata(tid, espec, Servicio.CFDI, Direccion.EMITIDAS, per)

    assert cli.solicitudes == 1
    assert "FOLIO-CADUCO" not in cli.folios_verificados


def test_no_retoma_solicitud_ya_terminada(tmp_path):
    """Una solicitud con estado_sat ya escrito está cerrada; no se retoma."""
    repo = _repo_con_fiel(tmp_path)
    per = Periodo(datetime(2024, 1, 1), datetime(2024, 12, 31, 23, 59, 59))
    _pendiente(repo, per, folio="FOLIO-TERMINADO", estado_sat=3)

    cli = CliVacio()
    orq = Orquestador(cli, repo, tmp_path / "datos", dormir=lambda s: None)
    espec = EspecTrabajo(rfc="RFC", periodo=per, servicios=(Servicio.CFDI,),
                         direcciones=(Direccion.EMITIDAS,), estado=Estado.TODOS)
    tid = repo.crear_trabajo("RFC", per, "Todos")
    orq._metadata(tid, espec, Servicio.CFDI, Direccion.EMITIDAS, per)

    assert cli.solicitudes == 1
    assert "FOLIO-TERMINADO" not in cli.folios_verificados


def test_no_retoma_folio_pedido_con_otro_estado(tmp_path):
    """Un folio pedido como Vigente no sirve si ahora se piden Todos: datos distintos."""
    repo = _repo_con_fiel(tmp_path)
    per = Periodo(datetime(2024, 1, 1), datetime(2024, 12, 31, 23, 59, 59))
    _pendiente(repo, per, folio="FOLIO-VIGENTE", estado_solicitado="Vigente")

    cli = CliVacio()
    orq = Orquestador(cli, repo, tmp_path / "datos", dormir=lambda s: None)
    espec = EspecTrabajo(rfc="RFC", periodo=per, servicios=(Servicio.CFDI,),
                         direcciones=(Direccion.EMITIDAS,), estado=Estado.TODOS)
    tid = repo.crear_trabajo("RFC", per, "Todos")
    orq._metadata(tid, espec, Servicio.CFDI, Direccion.EMITIDAS, per)

    assert cli.solicitudes == 1
    assert "FOLIO-VIGENTE" not in cli.folios_verificados


def test_folio_retomado_ya_vencido_se_vuelve_a_pedir(tmp_path):
    """Si el SAT dice que el folio retomado está vencido, se pide uno nuevo en vez de abortar."""
    from descargasat.sat import errores
    repo = _repo_con_fiel(tmp_path)
    per = Periodo(datetime(2024, 1, 1), datetime(2024, 12, 31, 23, 59, 59))
    _pendiente(repo, per, folio="FOLIO-VENCIDO")

    class CliVence:
        def __init__(self): self.solicitudes = 0
        def solicitar(self, *a, **k):
            self.solicitudes += 1
            return "FOLIO-FRESCO"
        def verificar(self, servicio, folio):
            if folio == "FOLIO-VENCIDO":
                return ResultadoEstado(estado=errores.EST_VENCIDA, cod="5000",
                                       num_cfdis=0, paquetes=())
            return ResultadoEstado(estado=3, cod="5004", num_cfdis=0, paquetes=())
        def descargar(self, *a, **k): return b""

    cli = CliVence()
    eventos = []
    orq = Orquestador(cli, repo, tmp_path / "datos",
                      emitir=lambda e: eventos.append(e), dormir=lambda s: None)
    espec = EspecTrabajo(rfc="RFC", periodo=per, servicios=(Servicio.CFDI,),
                         direcciones=(Direccion.EMITIDAS,), estado=Estado.TODOS)
    tid = repo.crear_trabajo("RFC", per, "Todos")
    orq._metadata(tid, espec, Servicio.CFDI, Direccion.EMITIDAS, per)   # no debe lanzar

    assert cli.solicitudes == 1, "debió pedir uno nuevo tras el vencido"
    assert any("ya no sirve" in e.mensaje for e in eventos)
    # el folio inservible queda marcado para no volver a retomarlo
    fila = repo.con.execute(
        "SELECT estado_sat FROM solicitud WHERE folio_sat='FOLIO-VENCIDO'").fetchone()
    assert fila["estado_sat"] == errores.EST_DESCARTADA


def test_solicitudes_en_vuelo_lista_solo_las_abiertas(tmp_path):
    """Sirve para avisar antes de encimar solicitudes, como pide el SAT."""
    from descargasat import config
    repo = _repo_con_fiel(tmp_path)
    p2021 = Periodo(datetime(2021, 1, 1), datetime(2021, 12, 31, 23, 59, 59))
    p2024 = Periodo(datetime(2024, 1, 1), datetime(2024, 12, 31, 23, 59, 59))
    p2023 = Periodo(datetime(2023, 1, 1), datetime(2023, 12, 31, 23, 59, 59))
    _pendiente(repo, p2021, folio="ABIERTA-1")
    _pendiente(repo, p2024, folio="ABIERTA-2")
    _pendiente(repo, p2023, folio="YA-CERRADA", estado_sat=3)
    _pendiente(repo, p2023, folio="MUY-VIEJA", horas=config.REUSO_FOLIO_H + 1)

    folios = {r["folio_sat"] for r in repo.solicitudes_en_vuelo("RFC", config.REUSO_FOLIO_H)}
    assert folios == {"ABIERTA-1", "ABIERTA-2"}
    assert repo.solicitudes_en_vuelo("OTRO-RFC", config.REUSO_FOLIO_H) == []


def test_espera_de_verificacion_escala_con_el_tiempo(tmp_path):
    """El SAT pide no saturarlo: la espera crece conforme la solicitud se alarga."""
    from descargasat import config
    repo = _repo_con_fiel(tmp_path)
    orq = Orquestador(None, repo, tmp_path / "datos", dormir=lambda s: None)
    assert orq._espera_verificacion(0) == 30
    assert orq._espera_verificacion(119) == 30
    assert orq._espera_verificacion(120) == 60
    assert orq._espera_verificacion(599) == 60
    assert orq._espera_verificacion(600) == 120
    assert orq._espera_verificacion(1799) == 120
    assert orq._espera_verificacion(1800) == config.ESPERA_VERIFICACION_MAX_S
    assert orq._espera_verificacion(100_000) == config.ESPERA_VERIFICACION_MAX_S


def test_poll_espacia_las_consultas_conforme_pasa_el_tiempo(tmp_path):
    """Una espera larga no debe traducirse en cientos de consultas al SAT."""
    repo = _repo_con_fiel(tmp_path)

    reloj = {"t": 0.0}
    esperas = []

    class CliLento:
        def __init__(self): self.n = 0
        def verificar(self, servicio, folio):
            self.n += 1
            # 3 horas simuladas antes de terminar
            return ResultadoEstado(estado=3 if reloj["t"] >= 10_800 else 2,
                                   cod="5000", num_cfdis=0, paquetes=())

    def dormir(s):
        esperas.append(s)
        reloj["t"] += s

    cli = CliLento()
    orq = Orquestador(cli, repo, tmp_path / "datos", dormir=dormir)
    orq._reloj = lambda: reloj["t"]
    orq._poll(Servicio.CFDI, "F1")

    assert cli.n < 80, f"demasiadas consultas para 3 h: {cli.n}"
    assert esperas[0] == 30, "debe empezar rápido para las solicitudes cortas"
    assert esperas[-1] == 300, "debe terminar espaciado para las largas"


def test_no_reintenta_errores_de_negocio_del_sat(tmp_path):
    """Un 5002 (solicitudes agotadas de por vida) NO se reintenta: propaga al instante."""
    from descargasat.sat import errores
    con = db.conectar(tmp_path / "d.sqlite"); db.crear_esquema(con)
    repo = Repositorio(con)

    class CliAgotado:
        def __init__(self): self.n = 0
        def verificar(self, servicio, folio):
            self.n += 1
            return ResultadoEstado(estado=2, cod="5002", num_cfdis=0, paquetes=())

    cli = CliAgotado()
    orq = Orquestador(cli, repo, tmp_path / "datos", dormir=lambda s: None)
    try:
        orq._poll(Servicio.CFDI, "FOLIO123")
        assert False, "debió lanzar SolicitudesAgotadas"
    except errores.SolicitudesAgotadas:
        pass
    assert cli.n == 1   # una sola llamada; no se reintentó

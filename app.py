import html
import logging
import os
import re
import smtplib
import sys
from calendar import monthrange
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify, send_file, abort
from flask_login import LoginManager, login_user, login_required, logout_user, current_user
from dotenv import load_dotenv

from database import (
    User,
    get_datos_usuario_web,
    cambiar_password,
    get_db_connection,
    get_feriados_lista,
    guardar_feriado,
    eliminar_feriado,
    guardar_horario,
    DIAS_HORARIO_DISPLAY,
    get_companias_selector,
    get_horarios_resumen_por_compania,
    get_horario_detalle_api,
    get_listado_marcas,
    insert_registro_asistencia_manual,
    inactivar_registro_asistencia,
    eliminar_registro_asistencia,
    get_tipos_justificacion,
    guardar_tipo_justificacion,
    eliminar_tipo_justificacion,
    get_lista_envio_alertas,
    actualizar_recibe_alertas,
    get_destinatarios_prueba_alertas_email,
    get_validaciones_marcas_sin_horario,
    get_validaciones_marcas_impares,
    get_periodos_planilla_por_compania,
    registrar_tardanza_planilla,
    get_faltas_regularizar,
    regularizar_faltas,
    bind_client_database_for_request,
    get_active_database,
    get_lista_acceso_marcador,
    actualizar_pin_marcador,
    eliminar_biometria_marcador,
    get_historial_solicitud_vacaciones,
    get_rangos_solicitud_vacaciones,
    registrar_solicitud_vacaciones,
    eliminar_solicitud_vacaciones,
    solicitud_vacaciones_tiene_cruce,
    get_resumen_solicitud_vacaciones,
    consultar_saldo_vacaciones_solicitud,
    get_max_dias_vacaciones,
    fecha_hoy_peru,
    _clave_solicitud_vacaciones,
    obtener_sustento_drive_ids_por_solicitudes,
    obtener_drive_file_id_sustento_vacaciones,
    aprobar_solicitud_vacaciones_con_sustento,
    resolver_accion_flujo_vacaciones,
    aprobar_paso_flujo_vacaciones,
    rechazar_paso_flujo_vacaciones,
    resumir_estado_flujo_vacaciones,
)
from google_drive import (
    carpeta_sustento_vacaciones_desde_env,
    nombre_archivo_sustento_vacaciones,
    nombre_archivo_sustento_papeleta,
    subir_pdf_sustento_drive,
    descargar_archivo_drive,
    mensaje_error_drive_para_usuario,
    codigo_error_drive_para_soporte,
)
from pathlib import Path
from papeletas import (
    listar_tipos_papeleta,
    get_historial_papeletas,
    registrar_papeleta,
    eliminar_papeleta,
    tipo_requiere_sustento,
    tiene_sustento_en_comments,
    parse_sustento_comments,
    obtener_comments_sustento_papeleta,
    guardar_sustento_local,
    carpeta_sustentos_locales,
    aprobar_paso_flujo_papeleta,
    rechazar_paso_flujo_papeleta,
)
from banco_horas import (
    get_resumen_banco_horas,
    registrar_sobretiempo,
    registrar_goce,
    get_historial_sobretiempo,
    get_historial_goce,
    eliminar_sobretiempo,
    eliminar_goce,
    minutos_a_horas_label,
    aprobar_paso_compensacion,
    rechazar_paso_compensacion,
)
from teletrabajo import (
    get_o_crear_acuerdo,
    calendario_mes,
    registrar_rol_teletrabajo,
    get_historial_roles,
    eliminar_rol_pendiente,
    label_dias_remotos,
    DIAS_SEMANA,
    aprobar_paso_teletrabajo,
    rechazar_paso_teletrabajo,
    listar_matriz,
    registrar_actividad_matriz,
    actualizar_avance_matriz,
    eliminar_actividad_matriz,
)
from ficha_datos import (
    obtener_datos_contacto_actuales,
    obtener_datos_educacion_actuales,
    listar_niveles_instruccion,
    listar_instituciones,
    listar_carreras,
    registrar_solicitud_contacto,
    registrar_solicitud_educacion,
    get_historial_contacto,
    get_historial_educacion,
    eliminar_solicitud_ficha,
    aprobar_paso_ficha,
    rechazar_paso_ficha,
)

load_dotenv()
app = Flask(__name__)
app.secret_key = os.getenv('FLASK_SECRET_KEY', 'dev-key-123')

logging.getLogger('werkzeug').setLevel(logging.ERROR)
sys.stdout.reconfigure(line_buffering=True)

login_manager = LoginManager(app)
login_manager.login_view = 'login'


@login_manager.unauthorized_handler
def _unauthorized_json_friendly():
    """Evita redirect HTML en fetch/XHR de aprobación (aparecía como 'error de red')."""
    path = request.path or ''
    wants_json = (
        path.startswith('/api/')
        or path.startswith('/aprobar-vacaciones')
        or path.startswith('/rechazar-vacaciones')
        or path.startswith('/reporte_aprobar_vacaciones')
        or path.startswith('/aprobar-papeletas')
        or path.startswith('/rechazar-papeletas')
        or path.startswith('/aprobar-compensaciones')
        or path.startswith('/rechazar-compensaciones')
        or path.startswith('/aprobar-teletrabajo')
        or path.startswith('/rechazar-teletrabajo')
        or path.startswith('/aprobar-ficha-datos')
        or path.startswith('/rechazar-ficha-datos')
        or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    )
    if wants_json:
        return jsonify({'error': 'Sesión expirada. Vuelva a iniciar sesión.'}), 401
    return redirect(url_for('login'))
login_manager.login_message_category = 'info'

@app.before_request
def _bind_db_router_request():
    bind_client_database_for_request()


def ensure_user_session():
    """Asegura que company y person estén en sesión."""
    if not session.get('company') or not session.get('person'):
        info = get_datos_usuario_web(current_user.id)
        if info:
            session['company'], session['person'] = info['company'], info['person']
            return info
    return {'company': session.get('company'), 'person': session.get('person')}


@app.template_filter('importe')
def format_importe(value):
    try:
        return '{:,.2f}'.format(float(value or 0))
    except Exception:
        return '0.00'


@app.template_filter('pct')
def format_pct(value):
    try:
        return '{:.2f} %'.format(float(value or 0))
    except Exception:
        return '0.00 %'


@app.template_filter('fecha')
def fecha_filter(value):
    """Formatea fecha a DD/MM/YYYY para plantillas (Solicitud de Vacaciones)."""
    if value is None or value == '':
        return ''
    if isinstance(value, datetime):
        return value.strftime('%d/%m/%Y')
    if isinstance(value, date):
        return value.strftime('%d/%m/%Y')
    s = str(value).strip()
    for fmt, n in (('%Y-%m-%d', 10), ('%Y%m%d', 8), ('%d/%m/%Y', 10)):
        try:
            return datetime.strptime(s[:n], fmt).strftime('%d/%m/%Y')
        except ValueError:
            continue
    return s[:10]


@app.context_processor
def inject_now():
    from web_access import session_can_menu

    sql_db = ''
    try:
        sql_db = get_active_database()
    except Exception:
        sql_db = ''

    def can_menu(code):
        if not current_user.is_authenticated:
            return False
        return session_can_menu(session, code)

    return {
        'now': datetime.now(),
        'sql_database': sql_db,
        'web_admin': bool(session.get('web_admin')) if current_user.is_authenticated else False,
        'web_access_unrestricted': bool(session.get('web_access_unrestricted', True))
            if current_user.is_authenticated else True,
        'can_menu': can_menu,
    }


def _load_web_access_into_session(userid=None):
    """Carga perfiles de menú en session (soft: falla → unrestricted)."""
    from web_access import apply_access_to_session, load_user_web_access
    uid = (userid or getattr(current_user, 'id', None) or session.get('login_userid') or '').strip()
    state = load_user_web_access(uid, get_db_connection)
    apply_access_to_session(session, state)
    return state


@app.before_request
def ensure_and_enforce_web_access():
    """Carga permisos si faltan y bloquea rutas sin menú asignado."""
    from web_access import first_allowed_endpoint, resolve_menu_for_request, session_can_menu

    if not current_user.is_authenticated:
        return None

    if 'web_access_unrestricted' not in session:
        _load_web_access_into_session()

    ep = request.endpoint
    path = request.path or ''
    if path.startswith('/static/'):
        return None

    menu_code = resolve_menu_for_request(ep, path)
    if not menu_code:
        return None
    if session_can_menu(session, menu_code):
        return None
    if path.startswith('/api/') and menu_code in ('perfiles_acceso', 'asignar_perfiles') and (
        session_can_menu(session, 'perfiles_acceso') or session_can_menu(session, 'asignar_perfiles')
    ):
        return None

    # Endpoints JSON de aprobación: nunca redirigir (el fetch del browser lo toma como error de red).
    json_action_prefixes = (
        '/api/',
        '/aprobar-vacaciones-nivel',
        '/rechazar-vacaciones-nivel',
        '/aprobar-vacaciones-con-sustento',
        '/reporte_aprobar_vacaciones',
        '/aprobar-papeletas-lista',
        '/aprobar-papeletas-nivel',
        '/rechazar-papeletas-nivel',
        '/aprobar-compensaciones-lista',
        '/aprobar-compensaciones-nivel',
        '/rechazar-compensaciones-nivel',
        '/aprobar-teletrabajo-lista',
        '/aprobar-teletrabajo-nivel',
        '/rechazar-teletrabajo-nivel',
        '/aprobar-ficha-datos-lista',
        '/aprobar-ficha-datos-nivel',
        '/rechazar-ficha-datos-nivel',
        '/api/ficha-datos',
    )
    if path.startswith(json_action_prefixes):
        return jsonify({"error": "No tiene permiso para esta opción."}), 403

    # Dashboard suele ser el landing por defecto: si no lo tiene, redirigir
    # en silencio al primer menú permitido (evita el aviso engañoso).
    target = first_allowed_endpoint(session)
    # Evita bucle: perfil con menús de Planillas que no mapean a rutas de Asistencia.
    if not target or target == ep:
        flash(
            'Su perfil no tiene opciones de Asistencia asignadas. '
            'Pida a un administrador que actualice Perfiles de acceso.',
            'warning',
        )
        if ep != 'login':
            logout_user()
            session.clear()
            return redirect(url_for('login'))
        return redirect(url_for('login'))
    target_menu = resolve_menu_for_request(target, '')
    if target_menu and not session_can_menu(session, target_menu):
        flash(
            'Su perfil no tiene opciones de Asistencia asignadas. '
            'Pida a un administrador que actualice Perfiles de acceso.',
            'warning',
        )
        logout_user()
        session.clear()
        return redirect(url_for('login'))
    if menu_code != 'dashboard':
        flash('No tiene permiso para acceder a esa opción.', 'warning')
    try:
        return redirect(url_for(target))
    except Exception:
        logout_user()
        session.clear()
        return redirect(url_for('login'))


def _as_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%Y%m%d'):
        try:
            return datetime.strptime(s[:10] if fmt != '%Y%m%d' else s[:8], fmt).date()
        except ValueError:
            continue
    return None


def _jsonable_value(value):
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, time):
        return value.strftime('%H:%M:%S')
    if isinstance(value, datetime):
        return value.strftime('%d/%m/%Y')
    if isinstance(value, date):
        return value.strftime('%d/%m/%Y')
    return value


def _report_column_name(name):
    """La primera columna del SP no tiene alias; pyodbc puede devolver '' → periodo_fmt."""
    if name is None:
        return 'periodo_fmt'
    if isinstance(name, str) and not name.strip():
        return 'periodo_fmt'
    return name


def _es_bd_hm_atilio():
    try:
        return (get_active_database() or '').strip().lower() == 'hm_atilio'
    except Exception:
        return False


def _normalize_pr_period(period_raw):
    """
    PRPeriod en BD es yyyymmdd (8 dígitos), p. ej. 20251212.
    Acepta también '2025-12-12' o '2025/12/12' por si el valor llegó formateado.
    """
    s = str(period_raw or '').strip().replace('-', '').replace('/', '')
    if len(s) >= 8 and s[:8].isdigit():
        return s[:8]
    return str(period_raw or '').strip()


def _report_params_from_json(req):
    """Extrae y normaliza los 4 parámetros del SP (mismo orden que SSMS)."""
    body = req.get_json(silent=True) or {}
    cia = str(body.get('cia') or '').strip()
    payrolltype = str(body.get('payrolltype') or '').strip()
    period = _normalize_pr_period(body.get('period'))
    person = str(body.get('person') or '').strip()
    if not (cia and payrolltype and period and person):
        return None
    return (cia, payrolltype, period, person)


def _fetch_first_nonempty_resultset(cursor):
    """
    Algunos SP devuelven resultsets vacíos antes del SELECT final;
    avanza con nextset() hasta encontrar filas (o se acaban los sets).
    """
    columns = []
    rows = []
    while True:
        if cursor.description:
            columns = [_report_column_name(c[0]) for c in cursor.description]
            rows = cursor.fetchall()
            if rows:
                return columns, rows
        if not cursor.nextset():
            break
    return columns, []


@login_manager.user_loader
def load_user(user_id):
    return User.get_user_by_id(user_id)


def _redirect_after_login():
    """Lleva al primer menú permitido (evita flash si no tiene Dashboard)."""
    from web_access import first_allowed_endpoint
    target = first_allowed_endpoint(session)
    if not target:
        flash(
            'Su perfil no tiene opciones de Asistencia asignadas. '
            'Pida a un administrador que actualice Perfiles de acceso.',
            'warning',
        )
        logout_user()
        session.clear()
        return redirect(url_for('login'))
    try:
        return redirect(url_for(target))
    except Exception:
        flash('No se pudo abrir el menú inicial de su perfil.', 'error')
        logout_user()
        session.clear()
        return redirect(url_for('login'))


@app.route('/')
@app.route('/login', methods=['GET'])
def login():
    if current_user.is_authenticated:
        return _redirect_after_login()
    return render_template('login.html')


@app.route('/login', methods=['POST'])
def login_post():
    username = (request.form.get('username') or '').strip()
    user = User.validate_user(username, request.form.get('password'))
    if user:
        login_user(user)
        session['login_userid'] = username
        ensure_user_session()
        _load_web_access_into_session(username)
        return _redirect_after_login()
    flash('Usuario o contraseña incorrectos.', 'error')
    return redirect(url_for('login'))


@app.route('/cambiar-password', methods=['POST'])
def change_password_route():
    username = (request.form.get('username') or '').strip()
    old_password = request.form.get('old_password') or ''
    new_password = request.form.get('new_password') or ''
    confirm = request.form.get('confirm_password') or ''
    if new_password != confirm:
        flash('Las contraseñas nuevas no coinciden.', 'error')
        return redirect(url_for('login'))
    user = User.validate_user(username, old_password)
    if not user:
        flash('Usuario o contraseña anterior incorrectos.', 'error')
        return redirect(url_for('login'))
    ok, msg = cambiar_password(user.id, old_password, new_password)
    flash(msg, 'success' if ok else 'error')
    return redirect(url_for('login'))


@app.route('/logout')
@login_required
def logout():
    session.clear()
    logout_user()
    return redirect(url_for('login'))


@app.route('/dashboard')
@login_required
def dashboard():
    ensure_user_session()
    return render_template('dashboard.html')


def _en_desarrollo(titulo):
    """Plantilla temporal hasta implementar cada pantalla."""
    return render_template('en_desarrollo.html', titulo=titulo)


@app.route('/reporte-resumen')
@login_required
def reporte_resumen():
    ensure_user_session()
    return render_template('reporte_resumen.html')


@app.route('/consulta-asistencia')
@login_required
def consulta_asistencia_page():
    """Portal Trabajador: resumen de asistencia solo del usuario logueado."""
    ensure_user_session()
    company, person = _vacaciones_company_person_solicitud()
    hoy = fecha_hoy_peru().date()
    fecha_ini = hoy.replace(day=1).strftime('%Y-%m-%d')
    fecha_fin = hoy.replace(day=monthrange(hoy.year, hoy.month)[1]).strftime('%Y-%m-%d')
    if not person:
        flash(
            'Su usuario no tiene un trabajador asociado. '
            'La consulta de asistencia requiere Person en sesión.',
            'warning',
        )
    return render_template(
        'consulta_asistencia.html',
        fecha_ini=fecha_ini,
        fecha_fin=fecha_fin,
        nombre_persona=_nombre_persona_sesion(person) if person else '',
    )


@app.route('/api/portal/consulta-asistencia', methods=['POST'])
@login_required
def api_consulta_asistencia():
    """Misma SP que resumen, pero fuerza cia/person de la sesión (perfil SIMPLE)."""
    ensure_user_session()
    company, person = _vacaciones_company_person_solicitud()
    body = request.get_json(silent=True) or {}
    fechaini = str(body.get('fechaini') or '').strip()
    fechafin = str(body.get('fechafin') or '').strip()

    if not company or not person:
        return jsonify({
            'error': 'No se pudo identificar su trabajador. Vuelva a iniciar sesión.',
        }), 400
    if not fechaini or not fechafin:
        return jsonify({'error': 'Debe indicar fecha inicio y fecha fin.'}), 400

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'EXEC sp_ca_ReporteResumenAsistencia_web @cia=?, @fechaini=?, @fechafin=?, @person=?',
            (company, fechaini, fechafin, person),
        )
        columns, rows = _fetch_first_nonempty_resultset(cursor)
        if not rows:
            return jsonify([])
        data = []
        for row in rows:
            item = {}
            for col, val in zip(columns, row):
                key = str(col).strip().lower()
                item[key] = _jsonable_value(val)
            data.append(item)
        return jsonify(data)
    except Exception as e:
        logging.exception('api_consulta_asistencia')
        return jsonify({'error': str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/reporte-consolidado')
@login_required
def reporte_consolidado():
    ensure_user_session()
    return render_template('reporte_consolidado.html')


def _companias_permitidas_ids():
    return {str(c.get('id', '')).strip() for c in get_companias_selector() if c.get('id') is not None}


def _marcas_fotos_base_url():
    """
    URL base del virtual directory FOTOS en IIS.
    Si se deja como ruta relativa (/FOTOS), el navegador pide la imagen al mismo host/puerto que Flask
    y falla si las fotos solo están en IIS. Use URL absoluta (https://servidor/FOTOS).
    """
    explicit = (os.getenv("MARCAS_FOTOS_BASE_URL") or "").strip()
    if explicit:
        return explicit.rstrip("/")
    srv = (os.getenv("SQL_SERVER") or "").strip()
    if srv:
        host = srv.split("\\")[0].strip()
        host = host.split(":")[0].strip() if host else ""
        if host and host.lower() not in ("localhost", "127.0.0.1", "(local)"):
            scheme = (os.getenv("MARCAS_FOTOS_SCHEME") or "https").strip().lower()
            if scheme not in ("http", "https"):
                scheme = "https"
            return f"{scheme}://{host}/FOTOS".rstrip("/")
    return "/FOTOS"


@app.route('/maestro-horarios')
@login_required
def maestro_horarios():
    ensure_user_session()
    companies = get_companias_selector()
    default_company = session.get('company') or ''
    if companies and default_company:
        ids = {str(c.get('id', '')).strip() for c in companies}
        if str(default_company).strip() not in ids and companies:
            default_company = companies[0].get('id', '')
    return render_template(
        'horarios.html',
        companies=companies,
        dias=DIAS_HORARIO_DISPLAY,
        default_company=default_company,
    )


@app.route('/api/horarios/lista', methods=['GET'])
@login_required
def api_horarios_lista():
    cia = (request.args.get('cia') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify([])
    data = get_horarios_resumen_por_compania(cia)
    return jsonify(data)


@app.route('/api/horarios/<int:id_horario>', methods=['GET'])
@login_required
def api_horario_detalle(id_horario):
    cia = (request.args.get('cia') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"error": "Compañía no válida."}), 400
    det = get_horario_detalle_api(id_horario, cia)
    if not det:
        return jsonify({"error": "Horario no encontrado."}), 404
    return jsonify(det)


@app.route('/tipos-justificacion')
@login_required
def tipos_justificacion():
    lista = get_tipos_justificacion()
    return render_template('justificaciones.html', justificaciones=lista)


@app.route('/api/justificaciones/guardar', methods=['POST'])
@login_required
def api_guardar_justificacion():
    data = request.get_json(silent=True) or {}
    usuario = str(getattr(current_user, 'username', '') or getattr(current_user, 'id', '') or '')[:20]
    ok, err = guardar_tipo_justificacion(data, usuario)
    if ok:
        return jsonify({"success": True})
    return jsonify({"success": False, "error": err or 'No se pudo guardar.'}), 400


@app.route('/api/justificaciones/eliminar/<int:id_justificacion>', methods=['DELETE'])
@login_required
def api_eliminar_justificacion(id_justificacion):
    ok = eliminar_tipo_justificacion(id_justificacion)
    return jsonify({"success": ok})


@app.route('/justificaciones_persona')
@login_required
def justificaciones_persona():
    ensure_user_session()
    raw = get_companias_selector()
    companies = [{"id": str(c.get("id", "")), "name": c.get("text", "")} for c in raw if c.get("id") is not None]
    default_company = str(session.get("company") or "").strip()
    if companies and default_company:
        ids = {c["id"] for c in companies}
        if default_company not in ids:
            default_company = companies[0]["id"]
    elif companies:
        default_company = companies[0]["id"]
    else:
        default_company = ""
    return render_template(
        'justificaciones_persona.html',
        companies=companies,
        default_company=default_company,
    )


@app.route('/asignacion_horarios')
@login_required
def asignacion_horarios():
    ensure_user_session()
    raw = get_companias_selector()
    companies = [{"id": str(c.get("id", "")), "name": c.get("text", "")} for c in raw if c.get("id") is not None]
    ids = [c["id"] for c in companies]
    if "BGT" in ids:
        default_company = "BGT"
    else:
        default_company = str(session.get("company") or "").strip()
        if companies and default_company:
            if default_company not in set(ids):
                default_company = companies[0]["id"]
        elif companies:
            default_company = companies[0]["id"]
        else:
            default_company = ""
    return render_template(
        'asignacion_horarios.html',
        companies=companies,
        default_company=default_company,
    )


@app.route('/api/horarios/listar')
@login_required
def api_listar_horarios_selector():
    cia = (request.args.get('cia') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida.", "data": []}), 400
    try:
        rows = get_horarios_resumen_por_compania(cia)
        data = [
            {
                "IdHorario": _jsonable_value(r.get("IdHorario")),
                "Descripcion": _jsonable_value(r.get("NombreHorario")),
            }
            for r in (rows or [])
        ]
        return jsonify({"success": True, "data": data})
    except Exception as e:
        logging.exception("api_listar_horarios_selector")
        return jsonify({"success": False, "error": str(e), "data": []}), 500


@app.route('/api/asignaciones/listar')
@login_required
def api_listar_asignaciones():
    cia = (request.args.get('cia') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida.", "data": []}), 400
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC [dbo].[sp_pr_horariosasignados_web] @cia=?", (cia,))
        data = []
        for row in cursor.fetchall():
            data.append(
                {
                    "IdAsignacion": _jsonable_value(getattr(row, 'IdAsignacion', None)),
                    "Person": _jsonable_value(getattr(row, 'person', None)),
                    "Name": _jsonable_value(getattr(row, 'name', None)),
                    "Horario": _jsonable_value(getattr(row, 'NombreHorario', None)),
                    "FechaInicio": _jsonable_value(getattr(row, 'fechinicio', None)),
                    "FechaFin": _jsonable_value(getattr(row, 'fechafin', None)),
                }
            )
        return jsonify({"success": True, "data": data})
    except Exception as e:
        logging.exception("api_listar_asignaciones")
        return jsonify({"success": False, "error": str(e), "data": []}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/asignaciones/guardar', methods=['POST'])
@login_required
def api_guardar_asignacion():
    body = request.get_json(silent=True) or {}
    cia = (body.get('cia') or '').strip()
    idhorario = body.get('idhorario')
    fecha_ini = (body.get('fecha_ini') or '').strip()
    fecha_fin = (body.get('fecha_fin') or '').strip()
    personas = body.get('personas') if isinstance(body.get('personas'), list) else []

    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida."}), 400
    if not idhorario:
        return jsonify({"success": False, "error": "Seleccione un horario."}), 400
    if not fecha_ini:
        return jsonify({"success": False, "error": "Indique fecha de inicio."}), 400
    if fecha_fin and fecha_fin < fecha_ini:
        return jsonify({"success": False, "error": "La fecha fin no puede ser menor que la fecha inicio."}), 400
    personas = [str(p).strip() for p in personas if str(p or '').strip()]
    if not personas:
        return jsonify({"success": False, "error": "Seleccione al menos un trabajador."}), 400

    usuario = str(
        getattr(current_user, 'username', '')
        or getattr(current_user, 'id', '')
        or ''
    )[:20]

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        for person in personas:
            cursor.execute(
                """
                INSERT INTO AsignacionHorarios (
                    Person, Company, IdHorario, FechaInicio, FechaFin,
                    FechaRegistro, XLastUser, XLastDate
                )
                VALUES (?, ?, ?, ?, ?, GETDATE(), ?, GETDATE())
                """,
                (person, cia, idhorario, fecha_ini, (fecha_fin or None), usuario),
            )
        conn.commit()
        return jsonify({"success": True})
    except Exception as e:
        logging.exception("api_guardar_asignacion")
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/asignaciones/actualizar', methods=['POST'])
@login_required
def api_actualizar_asignacion():
    body = request.get_json(silent=True) or {}
    cia = (body.get('cia') or '').strip()
    id_asignacion = body.get('id_asignacion')
    fecha_ini = (body.get('fecha_ini') or '').strip()
    fecha_fin = (body.get('fecha_fin') or '').strip()

    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida."}), 400
    try:
        id_asignacion = int(id_asignacion)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Asignación no válida."}), 400
    if id_asignacion <= 0:
        return jsonify({"success": False, "error": "Asignación no válida."}), 400
    if not fecha_ini:
        return jsonify({"success": False, "error": "Indique fecha de inicio."}), 400
    if fecha_fin and fecha_fin < fecha_ini:
        return jsonify({"success": False, "error": "La fecha fin no puede ser menor que la fecha inicio."}), 400

    usuario = str(
        getattr(current_user, 'username', '')
        or getattr(current_user, 'id', '')
        or ''
    )[:20]

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE AsignacionHorarios
            SET FechaInicio = ?, FechaFin = ?, XLastUser = ?, XLastDate = GETDATE()
            WHERE IdAsignacion = ? AND Company = ?
            """,
            (fecha_ini, (fecha_fin or None), usuario, id_asignacion, cia),
        )
        if cursor.rowcount == 0:
            return jsonify({"success": False, "error": "Asignación no encontrada."}), 404
        conn.commit()
        return jsonify({"success": True})
    except Exception as e:
        logging.exception("api_actualizar_asignacion")
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/asignaciones/eliminar/<int:id_asignacion>', methods=['DELETE'])
@login_required
def api_eliminar_asignacion(id_asignacion):
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM AsignacionHorarios WHERE IdAsignacion = ?", (id_asignacion,))
        conn.commit()
        return jsonify({"success": True})
    except Exception as e:
        logging.exception("api_eliminar_asignacion")
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/justificaciones_persona/listar')
@login_required
def api_listar_justificaciones_persona():
    cia = (request.args.get('cia') or '').strip()
    person = (request.args.get('person') or '0').strip() or '0'
    periodo = (request.args.get('periodo') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida.", "data": []}), 400
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        rango = None
        if periodo:
            cursor.execute(
                """
                SELECT MIN(CONVERT(DATE, DateBegin)), MAX(CONVERT(DATE, DateEnd))
                FROM PR_Period
                WHERE Company = ? AND PRPeriod = ?
                """,
                (cia, periodo),
            )
            r = cursor.fetchone()
            if not r or r[0] is None or r[1] is None:
                return jsonify({"success": True, "data": []})
            rango = (_as_date(r[0]), _as_date(r[1]))

        cursor.execute("EXEC [dbo].[sp_ca_listajustificaciones_web] @cia=?, @person=?", (cia, person))
        cols = [str(c[0]).strip() for c in (cursor.description or [])]
        cols_lower = [c.lower() for c in cols]
        idx_fi = cols_lower.index('fechainicio') if 'fechainicio' in cols_lower else None
        idx_ff = cols_lower.index('fechafin') if 'fechafin' in cols_lower else None
        data = []
        for row in cursor.fetchall():
            if rango and idx_fi is not None and idx_ff is not None:
                fi = _as_date(row[idx_fi])
                ff = _as_date(row[idx_ff])
                if fi is None or ff is None or fi > rango[1] or ff < rango[0]:
                    continue
            item = {}
            for i, col in enumerate(cols):
                key = col if col else f"col{i + 1}"
                item[key] = _jsonable_value(row[i])
            data.append(item)
        return jsonify({"success": True, "data": data})
    except Exception as e:
        logging.exception("api_listar_justificaciones_persona")
        return jsonify({"success": False, "error": str(e), "data": []}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/justificaciones_persona/tipos')
@login_required
def api_tipos_justificacion_persona():
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC [dbo].[sp_pr_selectortipojus_web]")
        cols = [str(c[0]).strip() for c in (cursor.description or [])]
        data = []
        for row in cursor.fetchall():
            item = {}
            for i, col in enumerate(cols):
                key = col if col else f"col{i + 1}"
                item[key] = _jsonable_value(row[i])
            data.append(item)
        return jsonify({"success": True, "data": data})
    except Exception as e:
        logging.exception("api_tipos_justificacion_persona")
        return jsonify({"success": False, "error": str(e), "data": []}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/justificaciones_persona/guardar', methods=['POST'])
@login_required
def api_guardar_justificacion_persona():
    form = request.form or {}
    record_id = (form.get('id') or '').strip()
    cia = (form.get('company') or '').strip()
    person = (form.get('person') or '').strip()
    id_justificacion = (form.get('idjustificacion') or '').strip()
    fecha_inicio = (form.get('fechainicio') or '').strip()
    fecha_fin = (form.get('fechafin') or '').strip()
    comentario = (form.get('comentario') or '').strip()

    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida."}), 400
    if not person:
        return jsonify({"success": False, "error": "Seleccione trabajador."}), 400
    if not id_justificacion:
        return jsonify({"success": False, "error": "Seleccione tipo de justificación."}), 400
    if not fecha_inicio or not fecha_fin:
        return jsonify({"success": False, "error": "Fecha inicio y fin son obligatorias."}), 400
    if fecha_fin < fecha_inicio:
        return jsonify({"success": False, "error": "La fecha fin no puede ser menor que la fecha inicio."}), 400

    usuario = str(
        getattr(current_user, 'username', '')
        or getattr(current_user, 'id', '')
        or ''
    )[:20]

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        if record_id:
            query = """
                UPDATE CA_JustificacionPersona SET
                    IdJustificacion=?,
                    FechaInicio=?,
                    FechaFin=?,
                    Comentario=?,
                    xlastuser=?,
                    xlastdate=GETDATE()
                WHERE Id=?
            """
            params = (id_justificacion, fecha_inicio, fecha_fin, comentario, usuario, record_id)
        else:
            query = """
                INSERT INTO CA_JustificacionPersona (
                    company, Person, IdJustificacion, FechaInicio, FechaFin, Comentario, xlastuser
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """
            params = (cia, person, id_justificacion, fecha_inicio, fecha_fin, comentario, usuario)

        cursor.execute(query, params)
        conn.commit()
        return jsonify({"success": True})
    except Exception as e:
        logging.exception("api_guardar_justificacion_persona")
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/justificaciones_persona/eliminar/<int:record_id>', methods=['DELETE'])
@login_required
def api_eliminar_justificacion_persona(record_id):
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT TOP 1 company, Person, FechaInicio, FechaFin
            FROM CA_JustificacionPersona
            WHERE Id=?
            """,
            (record_id,),
        )
        row = cursor.fetchone()
        if not row:
            return jsonify({"success": False, "error": "No se encontró la justificación."}), 404

        cia = _jsonable_value(getattr(row, "company", None))
        person = _jsonable_value(getattr(row, "Person", None))
        fecha_inicio = getattr(row, "FechaInicio", None)
        fecha_fin = getattr(row, "FechaFin", None)
        if not cia or not person or not fecha_inicio or not fecha_fin:
            return jsonify({"success": False, "error": "La justificación no tiene datos válidos para reproceso."}), 400

        cursor.execute("DELETE FROM CA_JustificacionPersona WHERE Id=?", (record_id,))
        # Reprocesa asistencia para recalcular el rango afectado por la justificación eliminada.
        cursor.execute(
            "EXEC [dbo].[sp_ca_procesarasistencia_web] @cia=?, @person=?, @fechaini=?, @fechafin=?",
            (cia, person, fecha_inicio, fecha_fin),
        )
        conn.commit()
        return jsonify({"success": True})
    except Exception as e:
        logging.exception("api_eliminar_justificacion_persona")
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/feriados')
@login_required
def feriados_page():
    lista = get_feriados_lista()
    return render_template('feriados.html', feriados=lista)


@app.route('/api/feriados/guardar', methods=['POST'])
@login_required
def api_guardar_feriado():
    data = request.get_json(silent=True) or {}
    fecha = (data.get('fecha') or '').strip()
    motivo = (data.get('motivo') or '').strip()
    es_recuperable = bool(data.get('esRecuperable'))

    if not fecha or not motivo:
        return jsonify({"success": False, "error": "Fecha y motivo son obligatorios."}), 400

    success = guardar_feriado(fecha, motivo, es_recuperable, current_user.id)
    return jsonify({"success": success})


@app.route('/api/feriados/eliminar/<int:id_feriado>', methods=['DELETE'])
@login_required
def api_eliminar_feriado(id_feriado):
    success = eliminar_feriado(id_feriado)
    return jsonify({"success": success})


@app.route('/configurar-alertas')
@login_required
def configurar_alertas():
    ensure_user_session()
    companies = get_companias_selector()
    default_company = session.get('company') or ''
    if companies and default_company:
        ids = {str(c.get('id', '')).strip() for c in companies}
        if str(default_company).strip() not in ids and companies:
            default_company = companies[0].get('id', '')
    return render_template(
        'configurar_alertas.html',
        companies=companies,
        default_company=default_company,
    )


def _vacaciones_company_person_solicitud():
    """Compañía y Person del usuario logueado (sesión Asistencia)."""
    ensure_user_session()
    company = str(session.get('company') or '').strip()
    person = str(session.get('person') or '').strip()
    if person in ('0',):
        person = ''
    return company, person


def _es_perfil_simple_web():
    """Perfil de acceso web SIMPLE (Portal Trabajador: solo su información)."""
    return str(session.get('web_profilecode') or '').strip().upper() == 'SIMPLE'


def _portal_effective_company_lock():
    """Compañía fija si perfil SIMPLE."""
    if not _es_perfil_simple_web():
        return None
    company, _ = _vacaciones_company_person_solicitud()
    return company or None


def _portal_effective_person_lock():
    """Person fijo si perfil SIMPLE."""
    if not _es_perfil_simple_web():
        return None
    _, person = _vacaciones_company_person_solicitud()
    return person or None


def _descripcion_compania_selector(codigo):
    codigo = str(codigo or '').strip()
    if not codigo:
        return ''
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('EXEC sp_pr_selectorcompanias_web')
        for r in cursor.fetchall():
            if str(getattr(r, 'Company', r[0])).strip() == codigo:
                desc = getattr(r, 'description', None)
                if desc is None and len(r) > 1:
                    desc = r[1]
                return str(desc).strip() if desc is not None else codigo
    except Exception:
        logging.exception('_descripcion_compania_selector')
        return codigo
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass
    return codigo


def _nombre_persona_sesion(person_code):
    person_code = str(person_code or '').strip()
    nombre = str(getattr(current_user, 'nombre', None) or '').strip()
    if nombre:
        return nombre
    if not person_code:
        return ''
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT TOP 1 Name FROM SY_Person WHERE Person = ?', (person_code,))
        row = cursor.fetchone()
        if row and row[0]:
            return str(row[0]).strip()
    except Exception:
        logging.exception('_nombre_persona_sesion')
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass
    return person_code


def _reporte_filtros_perfil_template_context():
    """SIMPLE fija compañía y trabajador (como Portal Minero)."""
    ensure_user_session()
    lock_cia = _portal_effective_company_lock()
    lock_person = _portal_effective_person_lock()
    person_name = _nombre_persona_sesion(lock_person) if lock_person else ''
    return {
        'minero_restringe_compania': bool(lock_cia),
        'minero_compania_codigo': lock_cia or '',
        'minero_compania_text': _descripcion_compania_selector(lock_cia) if lock_cia else '',
        'simple_restringe_trabajador': bool(lock_person),
        'simple_trabajador_codigo': lock_person or '',
        'simple_trabajador_nombre': person_name or lock_person or '',
    }


def _reporte_compania_usuario_logueado():
    """Compañía del usuario logueado (sesión)."""
    ensure_user_session()
    return str(session.get('company') or getattr(current_user, 'company', None) or '').strip()


def _reporte_aprobar_vacaciones_template_context():
    """Aprobar Vacaciones: compañía fija del usuario logueado."""
    ensure_user_session()
    cia = _reporte_compania_usuario_logueado()
    return {
        'minero_restringe_compania': True,
        'minero_compania_codigo': cia,
        'minero_compania_text': _descripcion_compania_selector(cia) if cia else cia,
        'simple_restringe_trabajador': False,
        'simple_trabajador_codigo': '',
        'simple_trabajador_nombre': '',
    }


def _status_vacaciones_reporte_text(status_code, flujo_detalle=None):
    code = str(status_code or '').strip().upper()
    detalle = str(flujo_detalle or '').strip()
    if detalle and code == 'P':
        return detalle
    if code == 'A':
        return 'Aprobado'
    if code == 'R':
        return 'Rechazado'
    if code == 'P':
        return 'Pendiente'
    return str(status_code or '').strip()


def _fmt_periodo_yyyy_mm(val):
    """Periodo para columnas de reporte: YYYY-MM (p. ej. 20250301 → 2025-03)."""
    if val is None:
        return ''
    s = re.sub(r'\D', '', str(val).strip())
    if len(s) >= 6:
        return f'{s[:4]}-{s[4:6]}'
    return str(val).strip()


def _dicts_last_nonempty_resultset(cursor):
    """Último result set con filas (SPs con DML previo al SELECT)."""
    last_out = []
    while True:
        if cursor.description:
            cols = [str(c[0]).strip() for c in cursor.description]
            rows = cursor.fetchall()
            if rows:
                out = []
                for row in rows:
                    rd = {}
                    for i, cname in enumerate(cols):
                        key = (cname or f'col{i}').lower()
                        rd[key] = row[i]
                    out.append(rd)
                last_out = out
        if not cursor.nextset():
            break
    return last_out


def _parse_fecha_reporte_saldo(raw):
    """Fecha de corte para sp_pr_reportesaldos_total_web (por defecto hoy)."""
    if raw is None or str(raw).strip() == '':
        return datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    s = str(raw).strip()
    if 'T' in s:
        s = s.split('T')[0]
    s = s.replace('/', '-')[:10]
    try:
        return datetime.strptime(s[:10], '%Y-%m-%d')
    except ValueError:
        try:
            return datetime.strptime(s[:10], '%d/%m/%Y')
        except ValueError:
            return datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)



def _dias_totales_vacaciones_ejercicio(company):
    if not company:
        return 30
    return get_max_dias_vacaciones(company) or 30


def _disponibles_vacaciones_ejercicio(company, person, control_year):
    year = str(control_year or '').strip()
    if not company or not person or len(year) != 4 or not year.isdigit():
        return 0.0
    saldo_sp = consultar_saldo_vacaciones_solicitud(company, person, year)
    dias_totales = _dias_totales_vacaciones_ejercicio(company)
    resumen = get_resumen_solicitud_vacaciones(company, person, year, dias_totales=dias_totales)
    consumidos = float(int(resumen.get('consumidos') or 0))
    return max(0.0, saldo_sp - consumidos)


def _historial_solicitud_vacaciones_items(rows, format_dates=False):
    historial = []
    for r in rows:
        status_code = str(r.get('status') or '').strip().upper() or 'P'
        date_begin = r.get('DateBegin')
        date_end = r.get('DateEnd')
        flujo = r.get('flujo') or resumir_estado_flujo_vacaciones(
            r.get('pasos_flujo') or [], status_code
        )
        # Solo eliminar si sigue pendiente y nadie aprobó un nivel
        pasos = r.get('pasos_flujo') or []
        alguien_aprobo = any(str(p.get('Estado') or '').upper() == 'A' for p in pasos)
        historial.append({
            'id': r.get('Id'),
            'date_begin': fecha_filter(date_begin) if format_dates else date_begin,
            'date_end': fecha_filter(date_end) if format_dates else date_end,
            'days': int(r.get('Days') or 0),
            'can_delete': status_code == 'P' and not alguien_aprobo,
            'control_year': str(r.get('ControlYear') or '').strip(),
            'status': status_code,
            'flujo_codigo': flujo.get('codigo'),
            'flujo_label': flujo.get('label') or '',
            'flujo_chip': flujo.get('chip') or 'secondary',
            'flujo_detalle': flujo.get('detalle') or '',
        })
    return historial


def _actor_flujo_vacaciones_ctx():
    """Person / perfil / menús del usuario logueado para resolver bandeja."""
    person = str(session.get('person') or '').strip()
    profilecode = str(session.get('web_profilecode') or '').strip() or None
    menus = list(session.get('web_menus') or [])
    unrestricted = bool(session.get('web_access_unrestricted'))
    web_admin = bool(session.get('web_admin'))
    return {
        'person_actor': person,
        'profilecode': profilecode,
        'menus': menus,
        'unrestricted': unrestricted,
        'web_admin': web_admin,
    }


def _days_between_calendar(fecha_inicio_str, fecha_fin_str):
    try:
        d1 = datetime.strptime(str(fecha_inicio_str).strip(), '%Y-%m-%d').date()
        d2 = datetime.strptime(str(fecha_fin_str).strip(), '%Y-%m-%d').date()
    except Exception:
        return 0
    if d2 < d1:
        return 0
    return (d2 - d1).days + 1


def _validar_fechas_solicitud_vacaciones(date_begin, date_end):
    hoy = fecha_hoy_peru().date()
    try:
        d1 = datetime.strptime(str(date_begin or '').strip(), '%Y-%m-%d').date()
        d2 = datetime.strptime(str(date_end or '').strip(), '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return False, 'Las fechas no son válidas.'
    if d1 < hoy:
        return False, 'La fecha de inicio no puede ser anterior a hoy.'
    if d2 < hoy:
        return False, 'La fecha de fin no puede ser anterior a hoy.'
    if d2 < d1:
        return False, 'La fecha de fin debe ser igual o posterior a la de inicio.'
    return True, ''


@app.route('/solicitud-vacaciones', methods=['GET', 'POST'])
@login_required
def solicitud_vacaciones_page():
    """Portal Trabajador — Solicitud de Vacaciones (réplica PortalMinero)."""
    ensure_user_session()
    company, person = _vacaciones_company_person_solicitud()
    hoy_peru = fecha_hoy_peru()
    current_year = str(hoy_peru.year)
    fecha_min_hoy = hoy_peru.strftime('%Y-%m-%d')

    if not person:
        flash(
            'Su usuario no tiene un trabajador asociado. '
            'La solicitud de vacaciones requiere Person en sesión (usuario vinculado a SY_Person).',
            'warning',
        )

    if request.method == 'POST':
        controlyear_param = str(request.form.get('controlyear') or '').strip()
        selected_year = controlyear_param if re.fullmatch(r'\d{4}', controlyear_param) else current_year
    else:
        controlyear_param = str(request.args.get('controlyear') or '').strip()
        selected_year = controlyear_param if re.fullmatch(r'\d{4}', controlyear_param) else current_year

    if request.method == 'POST' and request.form.get('action') == 'delete':
        solicitud_id = request.form.get('solicitud_id')
        delete_year = str(request.form.get('controlyear') or selected_year).strip()
        if not company or not person:
            flash('No se pudo identificar su usuario. Vuelva a iniciar sesión.', 'error')
        elif not solicitud_id:
            flash('Solicitud no válida.', 'warning')
        elif eliminar_solicitud_vacaciones(company, person, solicitud_id):
            flash('Solicitud eliminada correctamente.', 'success')
        else:
            flash('No se pudo eliminar la solicitud (solo pendientes pueden eliminarse).', 'warning')
        return redirect(url_for('solicitud_vacaciones_page', controlyear=delete_year))

    if request.method == 'POST' and request.form.get('action') != 'delete':
        date_begin = str(request.form.get('date_begin') or '').strip()
        date_end = str(request.form.get('date_end') or '').strip()
        comments = str(request.form.get('comments') or '').strip()
        days = _days_between_calendar(date_begin, date_end)
        disponibles = _disponibles_vacaciones_ejercicio(company, person, selected_year)

        if not company or not person:
            flash('No se pudo identificar su usuario. Vuelva a iniciar sesión.', 'error')
        elif not date_begin or not date_end:
            flash('Seleccione fecha de inicio y fin.', 'warning')
        else:
            ok_fechas, msg_fechas = _validar_fechas_solicitud_vacaciones(date_begin, date_end)
            if not ok_fechas:
                flash(msg_fechas, 'warning')
            elif days <= 0:
                flash('El rango de fechas no es válido.', 'warning')
            elif days > disponibles:
                flash('Los días solicitados superan el saldo disponible del ejercicio.', 'warning')
            elif solicitud_vacaciones_tiene_cruce(company, person, date_begin, date_end):
                flash('El rango de fechas se cruza con otra solicitud de vacaciones registrada.', 'warning')
            else:
                ok = registrar_solicitud_vacaciones(
                    company=company,
                    person=person,
                    date_begin=date_begin,
                    date_end=date_end,
                    days=days,
                    comments=comments,
                    control_year=selected_year,
                    user_id=current_user.id,
                )
                if ok:
                    flash('Solicitud de vacaciones registrada correctamente.', 'success')
                    return redirect(url_for('solicitud_vacaciones_page', controlyear=selected_year))
                if solicitud_vacaciones_tiene_cruce(company, person, date_begin, date_end):
                    flash('El rango de fechas se cruza con otra solicitud de vacaciones registrada.', 'warning')
                else:
                    flash('No se pudo registrar la solicitud. Intente nuevamente.', 'error')

    historial_rows = get_historial_solicitud_vacaciones(company, person, selected_year) if company and person else []
    historial = _historial_solicitud_vacaciones_items(historial_rows)
    years = sorted(
        {str(y) for y in range(2020, int(current_year) + 2)} | {selected_year},
        reverse=True,
    )
    dias_totales = _dias_totales_vacaciones_ejercicio(company)
    resumen = get_resumen_solicitud_vacaciones(
        company, person, selected_year, dias_totales=dias_totales
    ) if company and person else {'total': dias_totales, 'consumidos': 0, 'disponibles': dias_totales}
    kpi_disponibles = _disponibles_vacaciones_ejercicio(company, person, selected_year) if company and person else 0.0
    rangos_vacaciones = get_rangos_solicitud_vacaciones(company, person) if company and person else []
    return render_template(
        'solicitud_vacaciones.html',
        years=years,
        selected_year=selected_year,
        kpi_total=int(resumen.get('total') or dias_totales),
        kpi_consumidos=int(resumen.get('consumidos') or 0),
        kpi_disponibles='%.2f' % kpi_disponibles,
        kpi_disponibles_num=kpi_disponibles,
        historial=historial,
        rangos_vacaciones=rangos_vacaciones,
        fecha_min_hoy=fecha_min_hoy,
    )


@app.route('/api/solicitud-vacaciones/ejercicio')
@login_required
def api_solicitud_vacaciones_ejercicio():
    """KPI e historial del ejercicio (saldo por ControlYear)."""
    ensure_user_session()
    company, person = _vacaciones_company_person_solicitud()
    control_year = str(request.args.get('controlyear') or '').strip()
    if not re.fullmatch(r'\d{4}', control_year):
        return jsonify({'error': 'Ejercicio inválido'}), 400
    if not company or not person:
        return jsonify({'error': 'Usuario no identificado'}), 400

    dias_totales = _dias_totales_vacaciones_ejercicio(company)
    resumen = get_resumen_solicitud_vacaciones(
        company, person, control_year, dias_totales=dias_totales
    )
    historial_rows = get_historial_solicitud_vacaciones(company, person, control_year)
    historial = _historial_solicitud_vacaciones_items(historial_rows, format_dates=True)
    kpi_disp = _disponibles_vacaciones_ejercicio(company, person, control_year)
    return jsonify({
        'controlyear': control_year,
        'kpi_total': int(resumen.get('total') or dias_totales),
        'kpi_consumidos': int(resumen.get('consumidos') or 0),
        'kpi_disponibles': kpi_disp,
        'kpi_disponibles_fmt': '%.2f' % kpi_disp,
        'historial': historial,
    })


@app.route('/reporte-vacaciones-detalle')
@login_required
def reporte_vacaciones_detalle_page():
    return render_template(
        'reporte_vacaciones_detalle.html',
        **_reporte_filtros_perfil_template_context(),
    )


@app.route('/reporte_vacaciones_detalle', methods=['POST'])
@login_required
def reporte_vacaciones_detalle_post():
    """sp_pr_r019_vacationdetail_web @cia, @period, @person, @dni."""
    ensure_user_session()
    lock_cia = _portal_effective_company_lock()
    lock_person = _portal_effective_person_lock()
    body = request.get_json(silent=True) or {}
    cia = str(body.get('cia') or '').strip()
    if lock_cia:
        cia = lock_cia
    period_raw = body.get('period')
    ps = str(period_raw).strip() if period_raw is not None else ''
    if ps == '' or ps == '0':
        period = '0'
    else:
        period = _normalize_pr_period(period_raw)
    person = str(body.get('person') or '0').strip() or '0'
    if lock_person:
        person = lock_person
    dni = str(body.get('dni') or '').strip()
    if lock_person:
        dni = ''

    if not cia:
        return jsonify({"error": "Seleccione una compañía."}), 400

    headers_es = [
        'Periodo', 'Código', 'Nombre', 'Fecha inicio', 'Fecha fin',
        'Días', 'Año control', 'Cargo',
    ]
    keys_datos = ['person', 'name', 'datebegin', 'dateend', 'days', 'controlyear', 'cargo']

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_r019_vacationdetail_web @cia=?, @period=?, @person=?, @dni=?",
            (cia, period, person, dni),
        )
        rows = _dicts_first_nonempty_resultset(cursor)
        resultado = []
        for r in rows:
            fila = [_fmt_periodo_yyyy_mm(r.get('prperiod'))]
            for key in keys_datos:
                val = r.get(key)
                if key == 'days' and val is not None:
                    try:
                        fila.append(int(round(float(val))))
                    except Exception:
                        fila.append(_jsonable_value(val))
                else:
                    fila.append(_jsonable_value(val))
            resultado.append(fila)
        return jsonify({"headers": headers_es, "data": resultado})
    except Exception as e:
        logging.exception("reporte_vacaciones_detalle_post")
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/reporte-detalle-vacaciones')
@login_required
def reporte_detalle_vacaciones_page():
    if not _es_bd_hm_atilio():
        abort(404)
    return render_template('reporte_detalle_vacaciones.html')


@app.route('/reporte_detalle_vacaciones', methods=['POST'])
@login_required
def reporte_detalle_vacaciones_post():
    """sp_pr_r019_vacationdetail_web @cia, @payrolltype, @period, @person, @incluir_pagados."""
    if not _es_bd_hm_atilio():
        abort(404)
    body = request.get_json(silent=True) or {}
    cia = str(body.get('cia') or '').strip()
    payroll_type = str(body.get('payroll_type') or body.get('payrolltype') or '').strip()
    period_raw = body.get('period')
    ps = str(period_raw).strip() if period_raw is not None else ''
    if ps == '' or ps == '0':
        period = '0'
    else:
        period = _normalize_pr_period(period_raw)
    person = str(body.get('person') or '0').strip() or '0'
    incluir_raw = body.get('incluir_pagados')
    if incluir_raw is True or str(incluir_raw or '').strip().upper() in ('Y', '1', 'TRUE', 'S', 'SI', 'SÍ'):
        incluir_pagados = 'Y'
    else:
        incluir_pagados = 'N'

    if not cia:
        return jsonify({"error": "Seleccione una compañía."}), 400
    if not payroll_type:
        return jsonify({"error": "Debe indicar tipo de planilla."}), 400

    headers_es = [
        'Periodo',
        'Código',
        'Nombre',
        'Fecha inicio',
        'Fecha fin',
        'Días',
        'Año control',
        'Cargo',
        'Origen',
    ]
    keys_datos = ['person', 'name', 'datebegin', 'dateend', 'days', 'controlyear', 'cargo', 'origen']

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_r019_vacationdetail_web "
            "@cia=?, @payrolltype=?, @period=?, @person=?, @incluir_pagados=?",
            (cia, payroll_type, period, person, incluir_pagados),
        )
        rows = _dicts_first_nonempty_resultset(cursor)
        resultado = []
        for r in rows:
            fila = [_fmt_periodo_yyyy_mm(r.get('prperiod'))]
            for key in keys_datos:
                val = r.get(key)
                if key == 'days' and val is not None:
                    try:
                        fila.append(int(round(float(val))))
                    except Exception:
                        fila.append(_jsonable_value(val))
                elif key == 'origen':
                    fila.append(_jsonable_value(val) or 'Utilización')
                else:
                    fila.append(_jsonable_value(val))
            resultado.append(fila)
        return jsonify({"headers": headers_es, "data": resultado})
    except Exception as e:
        logging.exception("reporte_detalle_vacaciones_post")
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/reporte-descansos-medicos-detalle')
@login_required
def reporte_descansos_medicos_detalle_page():
    if not _es_bd_hm_atilio():
        abort(404)
    return render_template('reporte_descansos_detalle.html')


@app.route('/reporte_descansos_medicos_detalle', methods=['POST'])
@login_required
def reporte_descansos_medicos_detalle_post():
    """sp_pr_reportesdescansos_medicos_web: rango de periodos + cesados + activos."""
    if not _es_bd_hm_atilio():
        abort(404)
    body = request.get_json(silent=True) or {}
    cia = str(body.get('cia') or '').strip()
    payroll_type = str(body.get('payroll_type') or body.get('payrolltype') or '').strip()

    period_desde_raw = body.get('period_desde') or body.get('periodo_desde') or body.get('period')
    period_hasta_raw = body.get('period_hasta') or body.get('periodo_hasta') or period_desde_raw
    period_desde = _normalize_pr_period(period_desde_raw)
    period_hasta = _normalize_pr_period(period_hasta_raw)

    person = str(body.get('person') or '0').strip() or '0'
    mrt_raw = body.get('medicalresttype')
    mrs = str(mrt_raw).strip() if mrt_raw is not None else ''
    medicalresttype = '0' if mrs == '' or mrs == '0' else mrs

    cesados = str(body.get('cesados') or 'T').strip().upper()[:1] or 'T'
    if cesados not in ('T', 'Y', 'N'):
        cesados = 'T'
    activos = str(body.get('activos') or 'T').strip().upper()[:1] or 'T'
    if activos not in ('T', 'Y', 'N'):
        activos = 'T'

    if not cia:
        return jsonify({"error": "Seleccione una compañía."}), 400
    if not payroll_type:
        return jsonify({"error": "Debe indicar tipo de planilla."}), 400
    if not period_desde or not period_hasta:
        return jsonify({"error": "Seleccione periodo inicial y periodo final."}), 400

    p_desde = str(period_desde)[:6]
    p_hasta = str(period_hasta)[:6]
    if len(p_desde) < 6 or len(p_hasta) < 6:
        return jsonify({"error": "Periodos inválidos."}), 400
    if p_hasta < p_desde:
        return jsonify({"error": "El periodo final no puede ser menor al periodo inicial."}), 400

    headers_es = [
        'Periodo',
        'Código',
        'Nombre',
        'Fecha inicio',
        'Fecha fin',
        'Días',
        'Tipo de descanso',
        'CITT',
    ]
    keys_datos = ['person', 'name', 'datebegin', 'dateend', 'days', 'description', 'citt']

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_reportesdescansos_medicos_web "
            "@cia=?, @payrolltype=?, @period_desde=?, @period_hasta=?, "
            "@person=?, @medicalresttype=?, @cesados=?, @activos=?",
            (
                cia,
                payroll_type,
                period_desde,
                period_hasta,
                person,
                medicalresttype,
                cesados,
                activos,
            ),
        )
        rows = _dicts_first_nonempty_resultset(cursor)
        resultado = []
        for r in rows:
            fila = [_fmt_periodo_yyyy_mm(r.get('prperiod'))]
            for key in keys_datos:
                val = r.get(key)
                if key == 'days' and val is not None:
                    try:
                        fila.append(int(round(float(val))))
                    except Exception:
                        fila.append(_jsonable_value(val))
                else:
                    fila.append(_jsonable_value(val))
            resultado.append(fila)
        return jsonify({"headers": headers_es, "data": resultado})
    except Exception as e:
        logging.exception("reporte_descansos_medicos_detalle_post")
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/reporte-saldo-vacaciones')
@login_required
def reporte_saldo_vacaciones_page():
    return render_template(
        'reporte_saldo_vacaciones.html',
        **_reporte_filtros_perfil_template_context(),
    )


@app.route('/reporte_saldo_vacaciones', methods=['POST'])
@login_required
def reporte_saldo_vacaciones_post():
    """sp_pr_reportesaldos_total_web @company, @person, @date, @cesados, @dni."""
    ensure_user_session()
    lock_cia = _portal_effective_company_lock()
    lock_person = _portal_effective_person_lock()
    body = request.get_json(silent=True) or {}
    cia = str(body.get('cia') or '').strip()
    if lock_cia:
        cia = lock_cia
    person = str(body.get('person') or '0').strip() or '0'
    if lock_person:
        person = lock_person
    dni = str(body.get('dni') or '').strip()
    if lock_person:
        dni = ''
    fecha_corte = _parse_fecha_reporte_saldo(body.get('date') or body.get('fecha'))
    cesados_raw = str(body.get('cesados') or body.get('cesados_saldo') or 'T').strip().upper()
    cesados = cesados_raw if cesados_raw in ('T', 'Y', 'N') else 'T'

    if not cia:
        return jsonify({"error": "Seleccione una compañía."}), 400

    headers_es = [
        'Código', 'Nombre', 'Fecha ingreso', 'Fecha cese', 'Año control',
        'Fecha inicio', 'Fecha fin', 'Tomados', 'Pendientes', 'Vencidos', 'Truncos',
    ]
    keys_datos = [
        'codigo', 'nombre', 'fechaingreso', 'fechacese', 'controlyear',
        'fechainicio', 'fechafin', 'tomados', 'pendientes', 'vencidos', 'truncos',
    ]

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_reportesaldos_total_web @company=?, @person=?, @date=?, @cesados=?, @dni=?",
            (cia, person, fecha_corte, cesados, dni),
        )
        rows = _dicts_last_nonempty_resultset(cursor)
        resultado = []
        for r in rows:
            fila = []
            for key in keys_datos:
                val = r.get(key)
                if key == 'tomados' and val is not None:
                    try:
                        fila.append(int(round(float(val))))
                    except Exception:
                        fila.append(_jsonable_value(val))
                elif key in ('pendientes', 'vencidos') and val is not None:
                    try:
                        fila.append(float(val))
                    except Exception:
                        fila.append(_jsonable_value(val))
                else:
                    fila.append(_jsonable_value(val))
            resultado.append(fila)
        return jsonify({"headers": headers_es, "data": resultado})
    except Exception as e:
        logging.exception("reporte_saldo_vacaciones_post")
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/reporte-aprobar-vacaciones')
@login_required
def reporte_aprobar_vacaciones_page():
    ensure_user_session()
    return render_template(
        'reporte_aprobar_vacaciones.html',
        **_reporte_aprobar_vacaciones_template_context(),
    )


@app.route('/reporte_aprobar_vacaciones', methods=['POST'])
@login_required
def reporte_aprobar_vacaciones_post():
    """sp_pr_aprobarvacaciones_web @cia, @person, @dni."""
    ensure_user_session()
    body = request.get_json(silent=True) or {}
    cia = _reporte_compania_usuario_logueado()
    if not cia:
        cia = str(body.get('cia') or '').strip()
    person = str(body.get('person') or '0').strip() or '0'
    dni = str(body.get('dni') or '').strip()

    if not cia:
        return jsonify({'error': 'No se pudo identificar la compañía del usuario.'}), 400

    headers_es = [
        'Código', 'Nombre', 'Ejercicio', 'Fecha inicio', 'Fecha fin',
        'Estado / Flujo', 'Fecha aprobación',
    ]
    keys_datos = [
        'person', 'name', 'controlyear', 'datebegin', 'dateend',
        'status', 'approvaldate',
    ]
    actor = _actor_flujo_vacaciones_ctx()

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'EXEC sp_pr_aprobarvacaciones_web @cia=?, @person=?, @dni=?',
            (cia, person, dni),
        )
        rows = _dicts_first_nonempty_resultset(cursor)
        pares = []
        for r in rows:
            if str(r.get('status') or '').strip().upper() == 'A':
                rid = r.get('id')
                per = str(r.get('person') or '').strip()
                if rid is not None and per:
                    try:
                        pares.append((per, int(rid)))
                    except (TypeError, ValueError):
                        pass
        mapa_sustento = obtener_sustento_drive_ids_por_solicitudes(cia, pares)

        resultado = []
        rows_meta = []
        for r in rows:
            status_code = str(r.get('status') or '').strip().upper() or 'P'
            sid = r.get('id')
            try:
                sid_int = int(sid) if sid is not None else None
            except (TypeError, ValueError):
                sid_int = None
            person_row = str(r.get('person') or '').strip()
            flujo_detalle = str(r.get('descripcion_nivel') or r.get('estado_flujo') or '').strip()
            accion = {}
            if sid_int is not None and person_row and status_code == 'P':
                accion = resolver_accion_flujo_vacaciones(
                    cia, person_row, sid_int,
                    actor['person_actor'], actor['profilecode'],
                    menus=actor['menus'],
                    unrestricted=actor['unrestricted'],
                    web_admin=actor['web_admin'],
                    approval_userid=str(getattr(current_user, 'id', '') or ''),
                )
                resumen = accion.get('resumen') or {}
                flujo_detalle = resumen.get('detalle') or flujo_detalle
            elif status_code == 'A':
                flujo_detalle = 'Aprobado'
            elif status_code == 'R':
                flujo_detalle = 'Rechazado'

            fila = []
            for key in keys_datos:
                val = r.get(key)
                if key == 'status':
                    fila.append(_status_vacaciones_reporte_text(val, flujo_detalle))
                elif key in ('datebegin', 'dateend', 'approvaldate'):
                    fila.append(fecha_filter(val))
                else:
                    fila.append(_jsonable_value(val))
            resultado.append(fila)
            clave = _clave_solicitud_vacaciones(person_row, sid_int) if sid_int is not None else ''
            tiene_sustento = bool(clave and mapa_sustento.get(clave))
            can_approve = bool(accion.get('can_approve'))
            rows_meta.append({
                'id': _jsonable_value(sid),
                'person': person_row,
                'name': str(r.get('name') or '').strip(),
                'controlyear': str(r.get('controlyear') or '').strip(),
                'status': status_code,
                'flujo_detalle': flujo_detalle,
                'nivel_actual': _jsonable_value((accion.get('resumen') or {}).get('nivel_actual')),
                'total_niveles': _jsonable_value((accion.get('resumen') or {}).get('total_niveles')),
                'can_upload': bool(accion.get('can_upload_sustento')),
                'can_approve': can_approve,
                'can_reject': bool(accion.get('can_reject')),
                'can_download': tiene_sustento,
            })
        headers_es.append('Acciones')
        return jsonify({'headers': headers_es, 'data': resultado, 'rows_meta': rows_meta})
    except Exception as e:
        logging.exception('reporte_aprobar_vacaciones_post')
        return jsonify({'error': str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/sustento-vacaciones/descargar')
@login_required
def descargar_sustento_vacaciones():
    """Descarga PDF de sustento desde Drive (Comments: SUSTENTO_DRIVE:...)."""
    ensure_user_session()
    json_errors = request.headers.get('X-Fetch-Descarga') == '1'
    solicitud_id = request.args.get('solicitud_id')
    person = str(request.args.get('person') or '').strip()
    company = _reporte_compania_usuario_logueado()
    if not solicitud_id or not company:
        if json_errors:
            return jsonify({'error': 'Solicitud o compañía no indicada.'}), 400
        flash('Solicitud o compañía no indicada.', 'error')
        return redirect(url_for('reporte_aprobar_vacaciones_page'))

    drive_id = obtener_drive_file_id_sustento_vacaciones(solicitud_id, company, person=person)
    if not drive_id:
        if json_errors:
            return jsonify({'error': 'No hay sustento PDF registrado para esta solicitud.'}), 404
        flash('No hay sustento PDF registrado para esta solicitud.', 'error')
        return redirect(url_for('reporte_aprobar_vacaciones_page'))

    try:
        archivo_io, nombre_archivo, mime = descargar_archivo_drive(
            drive_id, app_root=app.root_path
        )
    except Exception as e:
        logging.exception('descargar_sustento_vacaciones solicitud_id=%s', solicitud_id)
        msg = mensaje_error_drive_para_usuario(e)
        code = codigo_error_drive_para_soporte(e)
        if json_errors:
            return jsonify({'error': msg, 'code': code}), 502
        flash(msg, 'error')
        return redirect(url_for('reporte_aprobar_vacaciones_page'))

    return send_file(
        archivo_io,
        as_attachment=True,
        download_name=nombre_archivo,
        mimetype=mime,
    )


@app.route('/aprobar-vacaciones-con-sustento', methods=['POST'])
@login_required
def aprobar_vacaciones_con_sustento():
    """Sube PDF de sustento a Drive y aprueba la solicitud (status A)."""
    ensure_user_session()
    solicitud_id = request.form.get('solicitud_id')
    person_dni = str(request.form.get('person_dni') or request.form.get('person') or '').strip()
    control_year = str(request.form.get('control_year') or request.form.get('controlyear') or '').strip()
    company = _reporte_compania_usuario_logueado()
    archivo = request.files.get('sustento_pdf')

    if not solicitud_id:
        return jsonify({'error': 'Solicitud no indicada.'}), 400
    if not company:
        return jsonify({'error': 'No se pudo identificar la compañía.'}), 400
    if not archivo or not archivo.filename:
        return jsonify({'error': 'Seleccione un archivo PDF de sustento.'}), 400

    nombre_orig = str(archivo.filename or '').strip().lower()
    if not nombre_orig.endswith('.pdf'):
        return jsonify({'error': 'El sustento debe ser un archivo PDF.'}), 400

    carpeta_info = carpeta_sustento_vacaciones_desde_env()
    folder_id = carpeta_info.get('folder_id')
    if not folder_id:
        return jsonify({
            'error': (
                'No hay carpeta de Drive para sustentos. Defina '
                'GOOGLE_DRIVE_FOLDER_SUSTENTO_VACACIONES con el ID o URL de la carpeta, '
                'compartida con la service account.'
            ),
        }), 400

    try:
        nombre_drive = nombre_archivo_sustento_vacaciones(person_dni, control_year)
        try:
            archivo.stream.seek(0)
        except Exception:
            pass
        file_id = subir_pdf_sustento_drive(
            folder_id, nombre_drive, archivo.stream, app_root=app.root_path
        )
        actor = _actor_flujo_vacaciones_ctx()
        ok = aprobar_solicitud_vacaciones_con_sustento(
            solicitud_id=solicitud_id,
            company=company,
            approval_user=current_user.id,
            drive_file_id=file_id,
            person=person_dni,
            person_actor=actor['person_actor'],
            profilecode=actor['profilecode'],
            menus=actor['menus'],
            unrestricted=actor['unrestricted'],
            web_admin=actor['web_admin'],
        )
        if not ok:
            return jsonify({
                'error': 'No se pudo aprobar la solicitud (ya fue procesada, no le corresponde el nivel o no existe).',
            }), 409
        return jsonify({
            'ok': True,
            'message': 'Solicitud aprobada y sustento cargado.',
            'drive_file_id': file_id,
            'file_name': nombre_drive,
        })
    except RuntimeError as e:
        return jsonify({'error': str(e)}), 500
    except Exception as e:
        logging.exception('aprobar_vacaciones_con_sustento')
        return jsonify({'error': str(e)}), 500


@app.route('/aprobar-vacaciones-nivel', methods=['POST'])
@login_required
def aprobar_vacaciones_nivel():
    """Aprueba el nivel pendiente del actor (jefe CC / RRHH) sin sustento PDF."""
    try:
        ensure_user_session()
        body = request.get_json(silent=True) or {}
        company = _reporte_compania_usuario_logueado()
        solicitud_id = body.get('solicitud_id') or request.form.get('solicitud_id')
        person_dni = str(
            body.get('person') or body.get('person_dni')
            or request.form.get('person') or request.form.get('person_dni') or ''
        ).strip()
        observacion = str(body.get('observacion') or request.form.get('observacion') or '').strip()
        if not company:
            return jsonify({'error': 'No se pudo identificar la compañía.'}), 400
        if not solicitud_id or not person_dni:
            return jsonify({'error': 'Solicitud o trabajador no indicado.'}), 400
        try:
            line_id = int(solicitud_id)
        except (TypeError, ValueError):
            return jsonify({'error': 'Solicitud no válida.'}), 400
        actor = _actor_flujo_vacaciones_ctx()
        ok, msg, info = aprobar_paso_flujo_vacaciones(
            company=company,
            person=person_dni,
            line=line_id,
            approval_user=current_user.id,
            person_actor=actor['person_actor'],
            profilecode=actor['profilecode'],
            menus=actor['menus'],
            unrestricted=actor['unrestricted'],
            web_admin=actor['web_admin'],
            observacion=observacion or None,
        )
        if not ok:
            return jsonify({'error': msg or 'No se pudo aprobar.'}), 409
        resumen = (info or {}).get('resumen') or {}
        return jsonify({
            'ok': True,
            'message': msg,
            'flujo': resumen,
        })
    except Exception as e:
        logging.exception('aprobar_vacaciones_nivel')
        return jsonify({'error': f'Error al aprobar: {e}'}), 500


@app.route('/rechazar-vacaciones-nivel', methods=['POST'])
@login_required
def rechazar_vacaciones_nivel():
    """Rechaza el nivel pendiente; motivo obligatorio."""
    try:
        ensure_user_session()
        body = request.get_json(silent=True) or {}
        company = _reporte_compania_usuario_logueado()
        solicitud_id = body.get('solicitud_id') or request.form.get('solicitud_id')
        person_dni = str(
            body.get('person') or body.get('person_dni')
            or request.form.get('person') or request.form.get('person_dni') or ''
        ).strip()
        observacion = str(body.get('observacion') or request.form.get('observacion') or '').strip()
        if not company:
            return jsonify({'error': 'No se pudo identificar la compañía.'}), 400
        if not solicitud_id or not person_dni:
            return jsonify({'error': 'Solicitud o trabajador no indicado.'}), 400
        if not observacion:
            return jsonify({'error': 'El motivo de rechazo es obligatorio.'}), 400
        try:
            line_id = int(solicitud_id)
        except (TypeError, ValueError):
            return jsonify({'error': 'Solicitud no válida.'}), 400
        actor = _actor_flujo_vacaciones_ctx()
        ok, msg, info = rechazar_paso_flujo_vacaciones(
            company=company,
            person=person_dni,
            line=line_id,
            approval_user=current_user.id,
            person_actor=actor['person_actor'],
            profilecode=actor['profilecode'],
            menus=actor['menus'],
            unrestricted=actor['unrestricted'],
            web_admin=actor['web_admin'],
            observacion=observacion,
        )
        if not ok:
            return jsonify({'error': msg or 'No se pudo rechazar.'}), 409
        return jsonify({'ok': True, 'message': msg, 'flujo': (info or {}).get('resumen')})
    except Exception as e:
        logging.exception('rechazar_vacaciones_nivel')
        return jsonify({'error': f'Error al rechazar: {e}'}), 500


def _detalle_papeleta_row(row):
    modo = str(row.get('Modo') or row.get('modo') or 'H').upper()
    if modo == 'D':
        fi = fecha_filter(row.get('FechaInicio') or row.get('fechainicio') or row.get('fecha_inicio'))
        ff = fecha_filter(row.get('FechaFin') or row.get('fechafin') or row.get('fecha_fin'))
        dias = row.get('Dias') if row.get('Dias') is not None else row.get('dias')
        return f"{fi} → {ff} ({dias or 0} día(s))"
    f = fecha_filter(row.get('Fecha') or row.get('fecha'))
    hi = str(row.get('HoraInicio') or row.get('horainicio') or row.get('hora_inicio') or '')[:5]
    hf = str(row.get('HoraFin') or row.get('horafin') or row.get('hora_fin') or '')[:5]
    horas = row.get('Horas') if row.get('Horas') is not None else row.get('horas')
    return f"{f} {hi}-{hf} ({horas or 0} h)"


def _historial_papeletas_items(rows):
    out = []
    for r in rows or []:
        flujo = r.get('flujo') or {}
        status = str(r.get('status') or '').upper()
        can_delete = status == 'P' and not any(
            str(p.get('Estado') or '').upper() == 'A' for p in (r.get('pasos_flujo') or [])
        )
        out.append({
            'id': r.get('Id'),
            'tipo_nombre': r.get('TipoNombre') or r.get('TipoCodigo') or '',
            'detalle': _detalle_papeleta_row(r),
            'flujo_label': flujo.get('label') or status,
            'flujo_chip': flujo.get('chip') or 'secondary',
            'flujo_detalle': flujo.get('detalle') or '',
            'can_delete': can_delete,
        })
    return out


@app.route('/solicitud-papeletas', methods=['GET', 'POST'])
@login_required
def solicitud_papeletas_page():
    ensure_user_session()
    company, person = _vacaciones_company_person_solicitud()
    hoy_peru = fecha_hoy_peru()
    fecha_min_hoy = hoy_peru.strftime('%Y-%m-%d')
    tipos = listar_tipos_papeleta()

    if not person:
        flash(
            'Su usuario no tiene un trabajador asociado. '
            'La solicitud de papeletas requiere Person en sesión.',
            'warning',
        )

    if request.method == 'POST' and request.form.get('action') == 'delete':
        solicitud_id = request.form.get('solicitud_id')
        if not company or not person:
            flash('No se pudo identificar su usuario. Vuelva a iniciar sesión.', 'error')
        elif not solicitud_id:
            flash('Solicitud no válida.', 'warning')
        elif eliminar_papeleta(company, person, solicitud_id):
            flash('Papeleta eliminada correctamente.', 'success')
        else:
            flash('No se pudo eliminar (solo pendientes sin aprobación parcial).', 'warning')
        return redirect(url_for('solicitud_papeletas_page'))

    if request.method == 'POST' and request.form.get('action') != 'delete':
        tipo_codigo = str(request.form.get('tipo_codigo') or '').strip().upper()
        modo = str(request.form.get('modo') or 'H').strip().upper()[:1]
        motivo = str(request.form.get('motivo') or '').strip()
        archivo = request.files.get('sustento')
        requiere = tipo_requiere_sustento(tipo_codigo) if tipo_codigo else False

        if not company or not person:
            flash('No se pudo identificar su usuario. Vuelva a iniciar sesión.', 'error')
        elif not tipo_codigo:
            flash('Seleccione el tipo de papeleta.', 'warning')
        elif not motivo:
            flash('Indique el motivo / fundamento.', 'warning')
        elif requiere and (not archivo or not archivo.filename):
            flash('Este tipo de papeleta requiere adjuntar sustento PDF.', 'warning')
        else:
            drive_file_id = None
            nombre_sustento = None
            ok_val = True
            fecha = hora_inicio = hora_fin = horas = None
            fecha_inicio = fecha_fin = dias = None

            if modo == 'D':
                fecha_inicio = str(request.form.get('fecha_inicio') or '').strip()
                fecha_fin = str(request.form.get('fecha_fin') or '').strip()
                ok_fechas, msg_fechas = _validar_fechas_solicitud_vacaciones(fecha_inicio, fecha_fin)
                if not ok_fechas:
                    flash(msg_fechas, 'warning')
                    ok_val = False
                else:
                    dias = _days_between_calendar(fecha_inicio, fecha_fin)
                    if dias <= 0:
                        flash('El rango de fechas no es válido.', 'warning')
                        ok_val = False
            else:
                modo = 'H'
                fecha = str(request.form.get('fecha') or '').strip()
                hora_inicio = str(request.form.get('hora_inicio') or '').strip()
                hora_fin = str(request.form.get('hora_fin') or '').strip()
                try:
                    horas = float(request.form.get('horas') or 0)
                except (TypeError, ValueError):
                    horas = 0
                if not fecha or not hora_inicio or not hora_fin:
                    flash('Complete fecha y horario.', 'warning')
                    ok_val = False
                else:
                    try:
                        d_fecha = datetime.strptime(fecha, '%Y-%m-%d').date()
                        if d_fecha < hoy_peru.date():
                            flash('La fecha no puede ser anterior a hoy.', 'warning')
                            ok_val = False
                    except ValueError:
                        flash('Fecha no válida.', 'warning')
                        ok_val = False
                    if ok_val and horas <= 0:
                        flash('La hora fin debe ser posterior a la hora inicio.', 'warning')
                        ok_val = False

            local_filename = None
            if ok_val and archivo and archivo.filename:
                nombre_orig = str(archivo.filename or '').strip().lower()
                if not nombre_orig.endswith('.pdf'):
                    flash('El sustento debe ser un archivo PDF.', 'warning')
                    ok_val = False
                else:
                    nombre_sustento = nombre_archivo_sustento_papeleta(
                        person, tipo_codigo, datetime.now().strftime('%Y%m%d%H%M%S')
                    )
                    try:
                        archivo.stream.seek(0)
                    except Exception:
                        pass
                    carpeta_info = carpeta_sustento_vacaciones_desde_env()
                    folder_id = carpeta_info.get('folder_id')
                    if folder_id:
                        try:
                            drive_file_id = subir_pdf_sustento_drive(
                                folder_id, nombre_sustento, archivo.stream, app_root=app.root_path
                            )
                        except Exception as e:
                            logging.exception('upload sustento papeleta drive')
                            flash(
                                f'No se pudo subir a Drive ({mensaje_error_drive_para_usuario(e)}). '
                                'Se guardará el PDF en esta PC.',
                                'warning',
                            )
                            try:
                                archivo.stream.seek(0)
                            except Exception:
                                pass
                            local_filename = guardar_sustento_local(
                                archivo.stream, nombre_sustento, app_root=app.root_path
                            )
                    else:
                        # Demo en la misma PC: sin Drive, guardar localmente
                        local_filename = guardar_sustento_local(
                            archivo.stream, nombre_sustento, app_root=app.root_path
                        )

            if ok_val:
                ok, line = registrar_papeleta(
                    company=company,
                    person=person,
                    tipo_codigo=tipo_codigo,
                    modo=modo,
                    motivo=motivo,
                    user_id=current_user.id,
                    fecha=fecha,
                    hora_inicio=hora_inicio,
                    hora_fin=hora_fin,
                    horas=horas,
                    fecha_inicio=fecha_inicio,
                    fecha_fin=fecha_fin,
                    dias=dias,
                    drive_file_id=drive_file_id,
                    local_sustento=local_filename,
                    nombre_sustento=nombre_sustento,
                )
                if ok:
                    flash('Papeleta registrada correctamente.', 'success')
                    return redirect(url_for('solicitud_papeletas_page'))
                flash('No se pudo registrar la papeleta. Intente nuevamente.', 'error')

    historial_rows = get_historial_papeletas(company, person) if company and person else []
    historial = _historial_papeletas_items(historial_rows)
    return render_template(
        'solicitud_papeletas.html',
        tipos=tipos,
        historial=historial,
        fecha_min_hoy=fecha_min_hoy,
    )


@app.route('/aprobar-papeletas')
@login_required
def aprobar_papeletas_page():
    ensure_user_session()
    return render_template('aprobar_papeletas.html')


@app.route('/aprobar-papeletas-lista', methods=['POST'])
@login_required
def aprobar_papeletas_lista():
    ensure_user_session()
    body = request.get_json(silent=True) or {}
    cia = _reporte_compania_usuario_logueado()
    dni = str(body.get('dni') or '').strip()
    if not cia:
        return jsonify({'error': 'No se pudo identificar la compañía del usuario.'}), 400
    actor = _actor_flujo_vacaciones_ctx()
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'EXEC sp_ca_aprobarpapeletas_web @cia=?, @person=?, @dni=?',
            (cia, '0', dni),
        )
        rows = _dicts_first_nonempty_resultset(cursor)
        out = []
        for r in rows:
            status_code = str(r.get('status') or '').strip().upper() or 'P'
            try:
                sid_int = int(r.get('id')) if r.get('id') is not None else None
            except (TypeError, ValueError):
                sid_int = None
            person_row = str(r.get('person') or '').strip()
            flujo_label = status_code
            flujo_chip = 'secondary'
            flujo_detalle = str(r.get('descripcion_nivel') or r.get('estado_flujo') or '').strip()
            can_approve = can_reject = False
            if sid_int is not None and person_row and status_code == 'P':
                from database import resolver_accion_flujo
                accion = resolver_accion_flujo(
                    cia, person_row, sid_int,
                    actor['person_actor'], actor['profilecode'],
                    menus=actor['menus'],
                    unrestricted=actor['unrestricted'],
                    web_admin=actor['web_admin'],
                    approval_userid=str(getattr(current_user, 'id', '') or ''),
                    tipo_solicitud='PAPELETA',
                )
                resumen = accion.get('resumen') or {}
                flujo_label = resumen.get('label') or flujo_detalle or 'Pendiente'
                flujo_chip = resumen.get('chip') or 'warning'
                flujo_detalle = resumen.get('detalle') or flujo_detalle
                can_approve = bool(accion.get('can_approve'))
                can_reject = bool(accion.get('can_reject'))
            elif status_code == 'A':
                flujo_label, flujo_chip, flujo_detalle = 'Aprobado', 'success', 'Aprobado'
            elif status_code == 'R':
                flujo_label, flujo_chip, flujo_detalle = 'Rechazado', 'danger', 'Rechazado'

            tiene_sustento = tiene_sustento_en_comments(r.get('comments'))
            out.append({
                'id': sid_int,
                'person': person_row,
                'name': str(r.get('name') or '').strip(),
                'tipo_nombre': str(r.get('tiponombre') or r.get('tipocodigo') or '').strip(),
                'detalle': _detalle_papeleta_row(r),
                'status': status_code,
                'flujo_label': flujo_label,
                'flujo_chip': flujo_chip,
                'flujo_detalle': flujo_detalle,
                'can_approve': can_approve,
                'can_reject': can_reject,
                'can_download': tiene_sustento,
            })
        return jsonify({'rows': out})
    except Exception as e:
        logging.exception('aprobar_papeletas_lista')
        return jsonify({'error': str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/aprobar-papeletas-nivel', methods=['POST'])
@login_required
def aprobar_papeletas_nivel():
    try:
        ensure_user_session()
        body = request.get_json(silent=True) or {}
        company = _reporte_compania_usuario_logueado()
        solicitud_id = body.get('solicitud_id') or request.form.get('solicitud_id')
        person_dni = str(
            body.get('person') or body.get('person_dni')
            or request.form.get('person') or request.form.get('person_dni') or ''
        ).strip()
        observacion = str(body.get('observacion') or request.form.get('observacion') or '').strip()
        if not company:
            return jsonify({'error': 'No se pudo identificar la compañía.'}), 400
        if not solicitud_id or not person_dni:
            return jsonify({'error': 'Solicitud o trabajador no indicado.'}), 400
        try:
            line_id = int(solicitud_id)
        except (TypeError, ValueError):
            return jsonify({'error': 'Solicitud no válida.'}), 400
        actor = _actor_flujo_vacaciones_ctx()
        ok, msg, info = aprobar_paso_flujo_papeleta(
            company=company,
            person=person_dni,
            line=line_id,
            approval_user=current_user.id,
            person_actor=actor['person_actor'],
            profilecode=actor['profilecode'],
            menus=actor['menus'],
            unrestricted=actor['unrestricted'],
            web_admin=actor['web_admin'],
            observacion=observacion or None,
        )
        if not ok:
            return jsonify({'error': msg or 'No se pudo aprobar.'}), 409
        return jsonify({'ok': True, 'message': msg, 'flujo': (info or {}).get('resumen')})
    except Exception as e:
        logging.exception('aprobar_papeletas_nivel')
        return jsonify({'error': f'Error al aprobar: {e}'}), 500


@app.route('/rechazar-papeletas-nivel', methods=['POST'])
@login_required
def rechazar_papeletas_nivel():
    try:
        ensure_user_session()
        body = request.get_json(silent=True) or {}
        company = _reporte_compania_usuario_logueado()
        solicitud_id = body.get('solicitud_id') or request.form.get('solicitud_id')
        person_dni = str(
            body.get('person') or body.get('person_dni')
            or request.form.get('person') or request.form.get('person_dni') or ''
        ).strip()
        observacion = str(body.get('observacion') or request.form.get('observacion') or '').strip()
        if not company:
            return jsonify({'error': 'No se pudo identificar la compañía.'}), 400
        if not solicitud_id or not person_dni:
            return jsonify({'error': 'Solicitud o trabajador no indicado.'}), 400
        if not observacion:
            return jsonify({'error': 'El motivo de rechazo es obligatorio.'}), 400
        try:
            line_id = int(solicitud_id)
        except (TypeError, ValueError):
            return jsonify({'error': 'Solicitud no válida.'}), 400
        actor = _actor_flujo_vacaciones_ctx()
        ok, msg, info = rechazar_paso_flujo_papeleta(
            company=company,
            person=person_dni,
            line=line_id,
            approval_user=current_user.id,
            person_actor=actor['person_actor'],
            profilecode=actor['profilecode'],
            menus=actor['menus'],
            unrestricted=actor['unrestricted'],
            web_admin=actor['web_admin'],
            observacion=observacion,
        )
        if not ok:
            return jsonify({'error': msg or 'No se pudo rechazar.'}), 409
        return jsonify({'ok': True, 'message': msg, 'flujo': (info or {}).get('resumen')})
    except Exception as e:
        logging.exception('rechazar_papeletas_nivel')
        return jsonify({'error': f'Error al rechazar: {e}'}), 500


@app.route('/sustento-papeletas/descargar')
@login_required
def descargar_sustento_papeleta():
    ensure_user_session()
    json_errors = request.headers.get('X-Fetch-Descarga') == '1'
    solicitud_id = request.args.get('solicitud_id')
    person = str(request.args.get('person') or '').strip()
    company = _reporte_compania_usuario_logueado()
    if not solicitud_id or not company or not person:
        if json_errors:
            return jsonify({'error': 'Solicitud o compañía no indicada.'}), 400
        flash('Solicitud o compañía no indicada.', 'error')
        return redirect(url_for('aprobar_papeletas_page'))
    comments, nombre_db = obtener_comments_sustento_papeleta(company, person, solicitud_id)
    info = parse_sustento_comments(comments)
    if not info.get('ref'):
        if json_errors:
            return jsonify({'error': 'No hay sustento PDF registrado.'}), 404
        flash('No hay sustento PDF registrado.', 'error')
        return redirect(url_for('aprobar_papeletas_page'))

    if info.get('tipo') == 'local':
        dest = carpeta_sustentos_locales(app.root_path) / Path(info['ref']).name
        if not dest.is_file():
            if json_errors:
                return jsonify({'error': 'El archivo local del sustento no existe.'}), 404
            flash('El archivo local del sustento no existe.', 'error')
            return redirect(url_for('aprobar_papeletas_page'))
        return send_file(
            dest,
            as_attachment=True,
            download_name=str(nombre_db or dest.name),
            mimetype='application/pdf',
        )

    try:
        archivo_io, nombre_archivo, mime = descargar_archivo_drive(
            info['ref'], app_root=app.root_path
        )
    except Exception as e:
        logging.exception('descargar_sustento_papeleta')
        msg = mensaje_error_drive_para_usuario(e)
        if json_errors:
            return jsonify({'error': msg}), 502
        flash(msg, 'error')
        return redirect(url_for('aprobar_papeletas_page'))
    return send_file(
        archivo_io,
        as_attachment=True,
        download_name=nombre_archivo,
        mimetype=mime,
    )


def _historial_banco_items(rows):
    out = []
    for r in rows or []:
        flujo = r.get('flujo') or {}
        status = str(r.get('status') or '').upper()
        can_delete = status == 'P' and not any(
            str(p.get('Estado') or '').upper() == 'A' for p in (r.get('pasos_flujo') or [])
        )
        hi = str(r.get('HoraInicio') or '')[:5]
        hf = str(r.get('HoraFin') or '')[:5]
        mins = int(r.get('Minutos') or 0)
        out.append({
            'id': r.get('Id'),
            'fecha_txt': fecha_filter(r.get('Fecha')),
            'horario': f'{hi}-{hf}',
            'horas_txt': f'{minutos_a_horas_label(mins):.2f}',
            'motivo': r.get('Motivo') or '',
            'flujo_label': flujo.get('label') or status,
            'flujo_chip': flujo.get('chip') or 'secondary',
            'can_delete': can_delete,
        })
    return out


@app.route('/banco-horas', methods=['GET', 'POST'])
@login_required
def banco_horas_page():
    ensure_user_session()
    company, person = _vacaciones_company_person_solicitud()
    hoy_peru = fecha_hoy_peru()
    fecha_min_hoy = hoy_peru.strftime('%Y-%m-%d')

    if not person:
        flash(
            'Su usuario no tiene un trabajador asociado. '
            'El banco de horas requiere Person en sesión.',
            'warning',
        )

    action = str(request.form.get('action') or '').strip() if request.method == 'POST' else ''

    if request.method == 'POST' and action == 'delete_st':
        sid = request.form.get('solicitud_id')
        if company and person and sid and eliminar_sobretiempo(company, person, sid):
            flash('Registro de sobretiempo eliminado.', 'success')
        else:
            flash('No se pudo eliminar (solo pendientes sin aprobación parcial).', 'warning')
        return redirect(url_for('banco_horas_page'))

    if request.method == 'POST' and action == 'delete_gc':
        sid = request.form.get('solicitud_id')
        if company and person and sid and eliminar_goce(company, person, sid):
            flash('Solicitud de goce eliminada.', 'success')
        else:
            flash('No se pudo eliminar (solo pendientes sin aprobación parcial).', 'warning')
        return redirect(url_for('banco_horas_page'))

    if request.method == 'POST' and action == 'sobretiempo':
        fecha = str(request.form.get('fecha') or '').strip()
        hi = str(request.form.get('hora_inicio') or '').strip()
        hf = str(request.form.get('hora_fin') or '').strip()
        motivo = str(request.form.get('motivo') or '').strip()
        archivo = request.files.get('sustento')
        if not company or not person:
            flash('No se pudo identificar su usuario.', 'error')
        elif not fecha or not hi or not hf or not motivo:
            flash('Complete fecha, horario y motivo.', 'warning')
        else:
            local_filename = None
            nombre_sustento = None
            if archivo and archivo.filename:
                if not str(archivo.filename).lower().endswith('.pdf'):
                    flash('El sustento debe ser PDF.', 'warning')
                    return redirect(url_for('banco_horas_page'))
                nombre_sustento = f"Sustento_Sobretiempo_{person}_{datetime.now().strftime('%Y%m%d%H%M%S')}.pdf"
                try:
                    archivo.stream.seek(0)
                except Exception:
                    pass
                local_filename = guardar_sustento_local(
                    archivo.stream, nombre_sustento, app_root=app.root_path
                )
            ok, _line, err = registrar_sobretiempo(
                company, person, fecha, hi, hf, motivo, current_user.id,
                local_sustento=local_filename, nombre_sustento=nombre_sustento,
            )
            if ok:
                flash('Sobretiempo registrado. Pendiente de aprobación.', 'success')
            else:
                flash(err or 'No se pudo registrar el sobretiempo.', 'error')
        return redirect(url_for('banco_horas_page'))

    if request.method == 'POST' and action == 'goce':
        fecha = str(request.form.get('fecha') or '').strip()
        hi = str(request.form.get('hora_inicio') or '').strip()
        hf = str(request.form.get('hora_fin') or '').strip()
        motivo = str(request.form.get('motivo') or '').strip()
        if not company or not person:
            flash('No se pudo identificar su usuario.', 'error')
        elif not fecha or not hi or not hf:
            flash('Complete fecha y horario de goce.', 'warning')
        else:
            ok, _line, err = registrar_goce(
                company, person, fecha, hi, hf, motivo, current_user.id
            )
            if ok:
                flash('Goce compensatorio solicitado. Pendiente de aprobación.', 'success')
            else:
                flash(err or 'No se pudo solicitar el goce.', 'warning')
        return redirect(url_for('banco_horas_page'))

    resumen = get_resumen_banco_horas(company, person) if company and person else {
        'saldo_favor': 0, 'deuda': 0, 'gozadas': 0, 'saldo_favor_min': 0,
    }
    historial_st = _historial_banco_items(
        get_historial_sobretiempo(company, person) if company and person else []
    )
    historial_gc = _historial_banco_items(
        get_historial_goce(company, person) if company and person else []
    )
    return render_template(
        'banco_horas.html',
        resumen=resumen,
        historial_st=historial_st,
        historial_gc=historial_gc,
        fecha_min_hoy=fecha_min_hoy,
    )


@app.route('/aprobar-compensaciones')
@login_required
def aprobar_compensaciones_page():
    ensure_user_session()
    return render_template('aprobar_compensaciones.html')


@app.route('/aprobar-compensaciones-lista', methods=['POST'])
@login_required
def aprobar_compensaciones_lista():
    ensure_user_session()
    body = request.get_json(silent=True) or {}
    cia = _reporte_compania_usuario_logueado()
    dni = str(body.get('dni') or '').strip()
    tipo_filtro = str(body.get('tipo') or '').strip().upper()
    if not cia:
        return jsonify({'error': 'No se pudo identificar la compañía del usuario.'}), 400
    actor = _actor_flujo_vacaciones_ctx()
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'EXEC sp_ca_aprobar_compensaciones_web @cia=?, @person=?, @dni=?',
            (cia, '0', dni),
        )
        rows = _dicts_first_nonempty_resultset(cursor)
        out = []
        for r in rows:
            tipo = str(r.get('tiposolicitud') or '').strip().upper()
            if tipo_filtro and tipo != tipo_filtro:
                continue
            status_code = str(r.get('status') or '').strip().upper() or 'P'
            try:
                sid_int = int(r.get('id')) if r.get('id') is not None else None
            except (TypeError, ValueError):
                sid_int = None
            person_row = str(r.get('person') or '').strip()
            flujo_label = status_code
            flujo_chip = 'secondary'
            flujo_detalle = str(r.get('descripcion_nivel') or r.get('estado_flujo') or '').strip()
            can_approve = can_reject = False
            if sid_int is not None and person_row and status_code == 'P' and tipo in ('SOBRETIEMPO', 'GOCE_COMP'):
                from database import resolver_accion_flujo
                accion = resolver_accion_flujo(
                    cia, person_row, sid_int,
                    actor['person_actor'], actor['profilecode'],
                    menus=actor['menus'],
                    unrestricted=actor['unrestricted'],
                    web_admin=actor['web_admin'],
                    approval_userid=str(getattr(current_user, 'id', '') or ''),
                    tipo_solicitud=tipo,
                )
                resumen = accion.get('resumen') or {}
                flujo_label = resumen.get('label') or flujo_detalle or 'Pendiente'
                flujo_chip = resumen.get('chip') or 'warning'
                flujo_detalle = resumen.get('detalle') or flujo_detalle
                can_approve = bool(accion.get('can_approve'))
                can_reject = bool(accion.get('can_reject'))
            elif status_code == 'A':
                flujo_label, flujo_chip, flujo_detalle = 'Aprobado', 'success', 'Aprobado'
            elif status_code == 'R':
                flujo_label, flujo_chip, flujo_detalle = 'Rechazado', 'danger', 'Rechazado'

            mins = 0
            try:
                mins = int(r.get('minutos') or 0)
            except (TypeError, ValueError):
                mins = 0
            hi = str(r.get('horainicio') or '')[:5]
            hf = str(r.get('horafin') or '')[:5]
            detalle = f"{fecha_filter(r.get('fecha'))} {hi}-{hf}"
            if r.get('motivo'):
                detalle = f"{detalle} · {str(r.get('motivo'))[:80]}"
            out.append({
                'id': sid_int,
                'person': person_row,
                'name': str(r.get('name') or '').strip(),
                'tipo': tipo,
                'detalle': detalle,
                'horas_txt': f'{minutos_a_horas_label(mins):.2f}',
                'status': status_code,
                'flujo_label': flujo_label,
                'flujo_chip': flujo_chip,
                'flujo_detalle': flujo_detalle,
                'can_approve': can_approve,
                'can_reject': can_reject,
            })
        return jsonify({'rows': out})
    except Exception as e:
        logging.exception('aprobar_compensaciones_lista')
        return jsonify({'error': str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/aprobar-compensaciones-nivel', methods=['POST'])
@login_required
def aprobar_compensaciones_nivel():
    try:
        ensure_user_session()
        body = request.get_json(silent=True) or {}
        company = _reporte_compania_usuario_logueado()
        solicitud_id = body.get('solicitud_id')
        person_dni = str(body.get('person') or '').strip()
        tipo = str(body.get('tipo_solicitud') or '').strip().upper()
        observacion = str(body.get('observacion') or '').strip()
        if not company:
            return jsonify({'error': 'No se pudo identificar la compañía.'}), 400
        if not solicitud_id or not person_dni or tipo not in ('SOBRETIEMPO', 'GOCE_COMP'):
            return jsonify({'error': 'Datos de solicitud incompletos.'}), 400
        try:
            line_id = int(solicitud_id)
        except (TypeError, ValueError):
            return jsonify({'error': 'Solicitud no válida.'}), 400
        actor = _actor_flujo_vacaciones_ctx()
        ok, msg, info = aprobar_paso_compensacion(
            company=company,
            person=person_dni,
            line=line_id,
            tipo_solicitud=tipo,
            approval_user=current_user.id,
            person_actor=actor['person_actor'],
            profilecode=actor['profilecode'],
            menus=actor['menus'],
            unrestricted=actor['unrestricted'],
            web_admin=actor['web_admin'],
            observacion=observacion or None,
        )
        if not ok:
            return jsonify({'error': msg or 'No se pudo aprobar.'}), 409
        return jsonify({'ok': True, 'message': msg, 'flujo': (info or {}).get('resumen')})
    except Exception as e:
        logging.exception('aprobar_compensaciones_nivel')
        return jsonify({'error': f'Error al aprobar: {e}'}), 500


@app.route('/rechazar-compensaciones-nivel', methods=['POST'])
@login_required
def rechazar_compensaciones_nivel():
    try:
        ensure_user_session()
        body = request.get_json(silent=True) or {}
        company = _reporte_compania_usuario_logueado()
        solicitud_id = body.get('solicitud_id')
        person_dni = str(body.get('person') or '').strip()
        tipo = str(body.get('tipo_solicitud') or '').strip().upper()
        observacion = str(body.get('observacion') or '').strip()
        if not company:
            return jsonify({'error': 'No se pudo identificar la compañía.'}), 400
        if not solicitud_id or not person_dni or tipo not in ('SOBRETIEMPO', 'GOCE_COMP'):
            return jsonify({'error': 'Datos de solicitud incompletos.'}), 400
        if not observacion:
            return jsonify({'error': 'El motivo de rechazo es obligatorio.'}), 400
        try:
            line_id = int(solicitud_id)
        except (TypeError, ValueError):
            return jsonify({'error': 'Solicitud no válida.'}), 400
        actor = _actor_flujo_vacaciones_ctx()
        ok, msg, info = rechazar_paso_compensacion(
            company=company,
            person=person_dni,
            line=line_id,
            tipo_solicitud=tipo,
            approval_user=current_user.id,
            person_actor=actor['person_actor'],
            profilecode=actor['profilecode'],
            menus=actor['menus'],
            unrestricted=actor['unrestricted'],
            web_admin=actor['web_admin'],
            observacion=observacion,
        )
        if not ok:
            return jsonify({'error': msg or 'No se pudo rechazar.'}), 409
        return jsonify({'ok': True, 'message': msg, 'flujo': (info or {}).get('resumen')})
    except Exception as e:
        logging.exception('rechazar_compensaciones_nivel')
        return jsonify({'error': f'Error al rechazar: {e}'}), 500


def _matriz_items(rows):
    out = []
    chip_map = {
        'CUMPLIDO': ('success', 'Cumplido'),
        'EN_PROCESO': ('warning', 'En proceso'),
        'OBSERVADO': ('danger', 'Observado'),
    }
    for r in rows or []:
        est = str(r.get('EstadoEval') or 'EN_PROCESO').upper()
        chip, label = chip_map.get(est, ('secondary', est))
        try:
            pct = float(r.get('PorcentajeAvance') or 0)
        except (TypeError, ValueError):
            pct = 0
        out.append({
            'id': r.get('Id'),
            'actividad': r.get('Actividad') or '',
            'entregable': r.get('Entregable') or '',
            'fecha_limite_txt': fecha_filter(r.get('FechaLimite')),
            'porcentaje': pct,
            'estado_chip': chip,
            'estado_label': label,
            'comentario_jefe': r.get('ComentarioJefe') or '',
        })
    return out


@app.route('/teletrabajo', methods=['GET', 'POST'])
@login_required
def teletrabajo_page():
    ensure_user_session()
    company, person = _vacaciones_company_person_solicitud()
    hoy = fecha_hoy_peru()
    periodo = str(request.values.get('periodo') or hoy.strftime('%Y-%m')).strip()
    if not re.fullmatch(r'\d{4}-\d{2}', periodo):
        periodo = hoy.strftime('%Y-%m')
    tab = str(request.values.get('tab') or 'prog').strip().lower()
    if tab not in ('prog', 'matriz'):
        tab = 'prog'

    if not person:
        flash('Su usuario no tiene trabajador asociado.', 'warning')

    action = str(request.form.get('action') or '').strip() if request.method == 'POST' else ''

    if request.method == 'POST' and action == 'delete_rol':
        sid = request.form.get('solicitud_id')
        if company and person and sid and eliminar_rol_pendiente(company, person, sid):
            flash('Solicitud de rol eliminada.', 'success')
        else:
            flash('No se pudo eliminar la solicitud.', 'warning')
        return redirect(url_for('teletrabajo_page', periodo=periodo, tab='prog'))

    if request.method == 'POST' and action == 'solicitar_rol':
        dias = request.form.getlist('dias_remotos')
        motivo = str(request.form.get('motivo') or '').strip()
        per_form = str(request.form.get('periodo') or periodo).strip()
        if not company or not person:
            flash('No se pudo identificar su usuario.', 'error')
        else:
            ok, _line, err = registrar_rol_teletrabajo(
                company, person, per_form, dias, motivo, current_user.id
            )
            if ok:
                flash('Rol enviado a aprobación (Jefe → RR.HH.).', 'success')
            else:
                flash(err or 'No se pudo registrar el rol.', 'warning')
        return redirect(url_for('teletrabajo_page', periodo=per_form or periodo, tab='prog'))

    if request.method == 'POST' and action == 'matriz_nueva':
        tab = 'matriz'
        per_form = str(request.form.get('periodo') or periodo).strip()
        ok, _line, err = registrar_actividad_matriz(
            company, person, per_form,
            request.form.get('actividad'),
            request.form.get('entregable'),
            request.form.get('fecha_limite'),
            current_user.id,
        )
        flash('Actividad registrada.' if ok else (err or 'No se pudo registrar.'), 'success' if ok else 'warning')
        return redirect(url_for('teletrabajo_page', periodo=per_form, tab='matriz'))

    if request.method == 'POST' and action == 'matriz_avance':
        tab = 'matriz'
        line = request.form.get('line')
        pct = request.form.get('porcentaje')
        if company and person and line and actualizar_avance_matriz(
            company, person, line, pct, user_id=current_user.id
        ):
            flash('Avance actualizado.', 'success')
        else:
            flash('No se pudo actualizar el avance.', 'warning')
        return redirect(url_for('teletrabajo_page', periodo=periodo, tab='matriz'))

    if request.method == 'POST' and action == 'matriz_evidencia':
        tab = 'matriz'
        line = request.form.get('line')
        archivo = request.files.get('evidencia')
        if not archivo or not archivo.filename:
            flash('Seleccione un PDF.', 'warning')
        elif not str(archivo.filename).lower().endswith('.pdf'):
            flash('La evidencia debe ser PDF.', 'warning')
        elif company and person and line:
            nombre = f"Evidencia_TT_{person}_{line}_{datetime.now().strftime('%Y%m%d%H%M%S')}.pdf"
            try:
                archivo.stream.seek(0)
            except Exception:
                pass
            local_name = guardar_sustento_local(archivo.stream, nombre, app_root=app.root_path)
            if actualizar_avance_matriz(
                company, person, line,
                request.form.get('porcentaje') or 0,
                user_id=current_user.id,
                local_sustento=local_name,
                nombre_sustento=nombre,
            ):
                flash('Evidencia adjuntada.', 'success')
            else:
                flash('No se pudo guardar la evidencia.', 'warning')
        return redirect(url_for('teletrabajo_page', periodo=periodo, tab='matriz'))

    if request.method == 'POST' and action == 'matriz_delete':
        tab = 'matriz'
        line = request.form.get('line')
        if company and person and line and eliminar_actividad_matriz(company, person, line):
            flash('Actividad eliminada.', 'success')
        else:
            flash('No se pudo eliminar.', 'warning')
        return redirect(url_for('teletrabajo_page', periodo=periodo, tab='matriz'))

    acuerdo = get_o_crear_acuerdo(company, person) if company and person else None
    y, m = int(periodo[:4]), int(periodo[5:7])
    semanas = calendario_mes(company, person, y, m) if company and person else []
    roles_raw = get_historial_roles(company, person) if company and person else []
    historial_roles = []
    for r in roles_raw:
        flujo = r.get('flujo') or {}
        status = str(r.get('status') or '').upper()
        can_delete = status == 'P' and not any(
            str(p.get('Estado') or '').upper() == 'A' for p in (r.get('pasos_flujo') or [])
        )
        historial_roles.append({
            'id': r.get('Id'),
            'periodo': r.get('Periodo'),
            'dias_label': r.get('dias_label') or label_dias_remotos(r.get('DiasRemotos')),
            'flujo_label': flujo.get('label') or status,
            'flujo_chip': flujo.get('chip') or 'secondary',
            'can_delete': can_delete,
        })
    matriz = _matriz_items(listar_matriz(company, person, periodo) if company and person else [])
    meses = {
        1: 'Enero', 2: 'Febrero', 3: 'Marzo', 4: 'Abril', 5: 'Mayo', 6: 'Junio',
        7: 'Julio', 8: 'Agosto', 9: 'Septiembre', 10: 'Octubre', 11: 'Noviembre', 12: 'Diciembre',
    }
    return render_template(
        'teletrabajo.html',
        acuerdo=acuerdo,
        nombre_persona=_nombre_persona_sesion(person) if person else '',
        periodo=periodo,
        periodo_label=f'{meses.get(m, m)} {y}',
        semanas=semanas,
        historial_roles=historial_roles,
        matriz=matriz,
        tab=tab,
        dias_semana_opts=[(n, DIAS_SEMANA[n]) for n in range(1, 6)],
    )


@app.route('/aprobar-teletrabajo')
@login_required
def aprobar_teletrabajo_page():
    ensure_user_session()
    return render_template('aprobar_teletrabajo.html')


@app.route('/aprobar-teletrabajo-lista', methods=['POST'])
@login_required
def aprobar_teletrabajo_lista():
    ensure_user_session()
    body = request.get_json(silent=True) or {}
    cia = _reporte_compania_usuario_logueado()
    dni = str(body.get('dni') or '').strip()
    if not cia:
        return jsonify({'error': 'No se pudo identificar la compañía del usuario.'}), 400
    actor = _actor_flujo_vacaciones_ctx()
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'EXEC sp_ca_aprobar_teletrabajo_web @cia=?, @person=?, @dni=?',
            (cia, '0', dni),
        )
        rows = _dicts_first_nonempty_resultset(cursor)
        out = []
        for r in rows:
            status_code = str(r.get('status') or '').strip().upper() or 'P'
            try:
                sid_int = int(r.get('id')) if r.get('id') is not None else None
            except (TypeError, ValueError):
                sid_int = None
            person_row = str(r.get('person') or '').strip()
            flujo_label = status_code
            flujo_chip = 'secondary'
            flujo_detalle = str(r.get('descripcion_nivel') or r.get('estado_flujo') or '').strip()
            can_approve = False
            if sid_int is not None and person_row and status_code == 'P':
                from database import resolver_accion_flujo
                accion = resolver_accion_flujo(
                    cia, person_row, sid_int,
                    actor['person_actor'], actor['profilecode'],
                    menus=actor['menus'],
                    unrestricted=actor['unrestricted'],
                    web_admin=actor['web_admin'],
                    approval_userid=str(getattr(current_user, 'id', '') or ''),
                    tipo_solicitud='TELETRABAJO',
                )
                resumen = accion.get('resumen') or {}
                flujo_label = resumen.get('label') or flujo_detalle or 'Pendiente'
                flujo_chip = resumen.get('chip') or 'warning'
                can_approve = bool(accion.get('can_approve'))
            elif status_code == 'A':
                flujo_label, flujo_chip = 'Aprobado', 'success'
            elif status_code == 'R':
                flujo_label, flujo_chip = 'Rechazado', 'danger'
            out.append({
                'id': sid_int,
                'person': person_row,
                'name': str(r.get('name') or '').strip(),
                'periodo': str(r.get('periodo') or '').strip(),
                'dias_label': label_dias_remotos(r.get('diasremotos')),
                'motivo': str(r.get('motivo') or '').strip(),
                'status': status_code,
                'flujo_label': flujo_label,
                'flujo_chip': flujo_chip,
                'can_approve': can_approve,
            })
        return jsonify({'rows': out})
    except Exception as e:
        logging.exception('aprobar_teletrabajo_lista')
        return jsonify({'error': str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/aprobar-teletrabajo-nivel', methods=['POST'])
@login_required
def aprobar_teletrabajo_nivel():
    try:
        ensure_user_session()
        body = request.get_json(silent=True) or {}
        company = _reporte_compania_usuario_logueado()
        solicitud_id = body.get('solicitud_id')
        person_dni = str(body.get('person') or '').strip()
        observacion = str(body.get('observacion') or '').strip()
        if not company:
            return jsonify({'error': 'No se pudo identificar la compañía.'}), 400
        if not solicitud_id or not person_dni:
            return jsonify({'error': 'Solicitud o trabajador no indicado.'}), 400
        try:
            line_id = int(solicitud_id)
        except (TypeError, ValueError):
            return jsonify({'error': 'Solicitud no válida.'}), 400
        actor = _actor_flujo_vacaciones_ctx()
        ok, msg, info = aprobar_paso_teletrabajo(
            company=company,
            person=person_dni,
            line=line_id,
            approval_user=current_user.id,
            person_actor=actor['person_actor'],
            profilecode=actor['profilecode'],
            menus=actor['menus'],
            unrestricted=actor['unrestricted'],
            web_admin=actor['web_admin'],
            observacion=observacion or None,
        )
        if not ok:
            return jsonify({'error': msg or 'No se pudo aprobar.'}), 409
        return jsonify({'ok': True, 'message': msg, 'flujo': (info or {}).get('resumen')})
    except Exception as e:
        logging.exception('aprobar_teletrabajo_nivel')
        return jsonify({'error': f'Error al aprobar: {e}'}), 500


@app.route('/rechazar-teletrabajo-nivel', methods=['POST'])
@login_required
def rechazar_teletrabajo_nivel():
    try:
        ensure_user_session()
        body = request.get_json(silent=True) or {}
        company = _reporte_compania_usuario_logueado()
        solicitud_id = body.get('solicitud_id')
        person_dni = str(body.get('person') or '').strip()
        observacion = str(body.get('observacion') or '').strip()
        if not company:
            return jsonify({'error': 'No se pudo identificar la compañía.'}), 400
        if not solicitud_id or not person_dni:
            return jsonify({'error': 'Solicitud o trabajador no indicado.'}), 400
        if not observacion:
            return jsonify({'error': 'El motivo de rechazo es obligatorio.'}), 400
        try:
            line_id = int(solicitud_id)
        except (TypeError, ValueError):
            return jsonify({'error': 'Solicitud no válida.'}), 400
        actor = _actor_flujo_vacaciones_ctx()
        ok, msg, info = rechazar_paso_teletrabajo(
            company=company,
            person=person_dni,
            line=line_id,
            approval_user=current_user.id,
            person_actor=actor['person_actor'],
            profilecode=actor['profilecode'],
            menus=actor['menus'],
            unrestricted=actor['unrestricted'],
            web_admin=actor['web_admin'],
            observacion=observacion,
        )
        if not ok:
            return jsonify({'error': msg or 'No se pudo rechazar.'}), 409
        return jsonify({'ok': True, 'message': msg, 'flujo': (info or {}).get('resumen')})
    except Exception as e:
        logging.exception('rechazar_teletrabajo_nivel')
        return jsonify({'error': f'Error al rechazar: {e}'}), 500


def _historial_ficha_items(rows, tipo):
    out = []
    for r in rows:
        flujo = r.get('flujo') or {}
        status = str(r.get('status') or '').upper()
        can_delete = status == 'P' and not any(
            str(p.get('Estado') or '').upper() == 'A' for p in (r.get('pasos_flujo') or [])
        )
        if tipo == 'FICHA_CONTACTO':
            detalle = (
                f"Tel: {r.get('SecTelephone') or '—'} · "
                f"Email: {r.get('Email') or '—'} · "
                f"Dir: {r.get('Address') or '—'}"
            )
        else:
            detalle = (
                f"Nivel: {r.get('InstructionLevel') or '—'} · "
                f"Inst: {r.get('CostCenter1') or '—'} · "
                f"Carrera: {r.get('CostCenter2') or '—'} · "
                f"Egreso: {r.get('AnioEgreso') or '—'}"
            )
        out.append({
            'id': r.get('Id'),
            'detalle': detalle,
            'flujo_label': flujo.get('label') or status,
            'flujo_chip': flujo.get('chip') or 'secondary',
            'can_delete': can_delete,
        })
    return out


@app.route('/ficha-datos', methods=['GET', 'POST'])
@login_required
def ficha_datos_page():
    ensure_user_session()
    company, person = _vacaciones_company_person_solicitud()
    tab = str(request.values.get('tab') or '').strip().lower()
    if tab not in ('contacto', 'educacion'):
        tab = 'contacto'

    if not person:
        flash('Su usuario no tiene trabajador asociado.', 'warning')

    action = str(request.form.get('action') or '').strip() if request.method == 'POST' else ''

    if request.method == 'POST' and action == 'delete_contacto':
        sid = request.form.get('solicitud_id')
        if company and person and sid and eliminar_solicitud_ficha(
            company, person, sid, 'FICHA_CONTACTO'
        ):
            flash('Solicitud de contacto eliminada.', 'success')
        else:
            flash('No se pudo eliminar la solicitud.', 'warning')
        return redirect(url_for('ficha_datos_page', tab='contacto'))

    if request.method == 'POST' and action == 'delete_educacion':
        sid = request.form.get('solicitud_id')
        if company and person and sid and eliminar_solicitud_ficha(
            company, person, sid, 'FICHA_EDUCACION'
        ):
            flash('Solicitud de educación eliminada.', 'success')
        else:
            flash('No se pudo eliminar la solicitud.', 'warning')
        return redirect(url_for('ficha_datos_page', tab='educacion'))

    if request.method == 'POST' and action == 'solicitud_contacto':
        if not company or not person:
            flash('No se pudo identificar su usuario.', 'error')
        else:
            ok, _line, err = registrar_solicitud_contacto(
                company, person,
                request.form.get('telefono'),
                request.form.get('email'),
                request.form.get('address'),
                request.form.get('localite'),
                request.form.get('motivo'),
                current_user.id,
            )
            if ok:
                flash('Solicitud de contacto enviada (Jefe → RR.HH.).', 'success')
            else:
                flash(err or 'No se pudo registrar la solicitud.', 'warning')
        return redirect(url_for('ficha_datos_page', tab='contacto'))

    if request.method == 'POST' and action == 'solicitud_educacion':
        tab = 'educacion'
        if not company or not person:
            flash('No se pudo identificar su usuario.', 'error')
        else:
            datos = {
                'instructionlevel': request.form.get('instructionlevel'),
                'costcenter1': request.form.get('costcenter1'),
                'costcenter2': request.form.get('costcenter2'),
                'anio_egreso': request.form.get('anio_egreso'),
                'specialty': request.form.get('specialty'),
                'profesionalstudiescentertype': request.form.get('profesionalstudiescentertype'),
                'istrainer': 'Y' if request.form.get('istrainer') else 'N',
                'indicator': request.form.get('indicator'),
            }
            ok, _line, err = registrar_solicitud_educacion(
                company, person, datos, request.form.get('motivo'), current_user.id,
            )
            if ok:
                flash('Solicitud de educación enviada (Jefe → RR.HH.).', 'success')
            else:
                flash(err or 'No se pudo registrar la solicitud.', 'warning')
        return redirect(url_for('ficha_datos_page', tab='educacion'))

    contacto = obtener_datos_contacto_actuales(company, person) if company and person else {}
    educacion = obtener_datos_educacion_actuales(company, person) if company and person else {}
    hist_contacto = _historial_ficha_items(
        get_historial_contacto(company, person) if company and person else [],
        'FICHA_CONTACTO',
    )
    hist_educacion = _historial_ficha_items(
        get_historial_educacion(company, person) if company and person else [],
        'FICHA_EDUCACION',
    )
    instituciones = listar_instituciones(company) if company else []
    carreras = []
    if company and educacion.get('costcenter1'):
        carreras = listar_carreras(company, educacion.get('costcenter1'))
    return render_template(
        'ficha_datos.html',
        nombre_persona=_nombre_persona_sesion(person) if person else (contacto.get('name') or ''),
        company=company or '',
        contacto=contacto,
        educacion=educacion,
        hist_contacto=hist_contacto,
        hist_educacion=hist_educacion,
        niveles=listar_niveles_instruccion(),
        instituciones=instituciones,
        carreras=carreras,
        tab=tab,
    )


@app.route('/api/ficha-datos/carreras')
@login_required
def api_ficha_carreras():
    ensure_user_session()
    company, _person = _vacaciones_company_person_solicitud()
    institucion = str(request.args.get('institucion') or '').strip()
    if not company or not institucion:
        return jsonify({'items': []})
    return jsonify({'items': listar_carreras(company, institucion)})


@app.route('/aprobar-ficha-datos')
@login_required
def aprobar_ficha_datos_page():
    ensure_user_session()
    return render_template('aprobar_ficha_datos.html')


@app.route('/aprobar-ficha-datos-lista', methods=['POST'])
@login_required
def aprobar_ficha_datos_lista():
    ensure_user_session()
    body = request.get_json(silent=True) or {}
    cia = _reporte_compania_usuario_logueado()
    dni = str(body.get('dni') or '').strip()
    tipo_filtro = str(body.get('tipo') or '').strip().upper()
    if not cia:
        return jsonify({'error': 'No se pudo identificar la compañía del usuario.'}), 400
    actor = _actor_flujo_vacaciones_ctx()
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'EXEC sp_ca_aprobar_ficha_datos_web @cia=?, @person=?, @dni=?',
            (cia, '0', dni),
        )
        rows = _dicts_first_nonempty_resultset(cursor)
        out = []
        for r in rows:
            tipo = str(r.get('tiposolicitud') or r.get('tipo') or '').strip().upper()
            if tipo_filtro and tipo != tipo_filtro:
                continue
            status_code = str(r.get('status') or '').strip().upper() or 'P'
            try:
                sid_int = int(r.get('id')) if r.get('id') is not None else None
            except (TypeError, ValueError):
                sid_int = None
            person_row = str(r.get('person') or '').strip()
            flujo_label = status_code
            flujo_chip = 'secondary'
            can_approve = False
            if sid_int is not None and person_row and status_code == 'P' and tipo:
                from database import resolver_accion_flujo
                accion = resolver_accion_flujo(
                    cia, person_row, sid_int,
                    actor['person_actor'], actor['profilecode'],
                    menus=actor['menus'],
                    unrestricted=actor['unrestricted'],
                    web_admin=actor['web_admin'],
                    approval_userid=str(getattr(current_user, 'id', '') or ''),
                    tipo_solicitud=tipo,
                )
                resumen = accion.get('resumen') or {}
                flujo_label = resumen.get('label') or str(r.get('descripcion_nivel') or '').strip() or 'Pendiente'
                flujo_chip = resumen.get('chip') or 'warning'
                can_approve = bool(accion.get('can_approve'))
            elif status_code == 'A':
                flujo_label, flujo_chip = 'Aprobado', 'success'
            elif status_code == 'R':
                flujo_label, flujo_chip = 'Rechazado', 'danger'
            out.append({
                'id': sid_int,
                'person': person_row,
                'name': str(r.get('name') or '').strip(),
                'tipo': tipo,
                'detalle': str(r.get('detalle') or '').strip(),
                'status': status_code,
                'flujo_label': flujo_label,
                'flujo_chip': flujo_chip,
                'can_approve': can_approve,
            })
        return jsonify({'rows': out})
    except Exception as e:
        logging.exception('aprobar_ficha_datos_lista')
        return jsonify({'error': str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/aprobar-ficha-datos-nivel', methods=['POST'])
@login_required
def aprobar_ficha_datos_nivel():
    try:
        ensure_user_session()
        body = request.get_json(silent=True) or {}
        company = _reporte_compania_usuario_logueado()
        solicitud_id = body.get('solicitud_id')
        person_dni = str(body.get('person') or '').strip()
        tipo = str(body.get('tipo_solicitud') or body.get('tipo') or '').strip().upper()
        observacion = str(body.get('observacion') or '').strip()
        if not company:
            return jsonify({'error': 'No se pudo identificar la compañía.'}), 400
        if not solicitud_id or not person_dni or not tipo:
            return jsonify({'error': 'Solicitud, trabajador o tipo no indicado.'}), 400
        try:
            line_id = int(solicitud_id)
        except (TypeError, ValueError):
            return jsonify({'error': 'Solicitud no válida.'}), 400
        actor = _actor_flujo_vacaciones_ctx()
        ok, msg, info = aprobar_paso_ficha(
            company=company,
            person=person_dni,
            line=line_id,
            tipo_solicitud=tipo,
            approval_user=current_user.id,
            person_actor=actor['person_actor'],
            profilecode=actor['profilecode'],
            menus=actor['menus'],
            unrestricted=actor['unrestricted'],
            web_admin=actor['web_admin'],
            observacion=observacion or None,
        )
        if not ok:
            return jsonify({'error': msg or 'No se pudo aprobar.'}), 409
        return jsonify({'ok': True, 'message': msg, 'flujo': (info or {}).get('resumen')})
    except Exception as e:
        logging.exception('aprobar_ficha_datos_nivel')
        return jsonify({'error': f'Error al aprobar: {e}'}), 500


@app.route('/rechazar-ficha-datos-nivel', methods=['POST'])
@login_required
def rechazar_ficha_datos_nivel():
    try:
        ensure_user_session()
        body = request.get_json(silent=True) or {}
        company = _reporte_compania_usuario_logueado()
        solicitud_id = body.get('solicitud_id')
        person_dni = str(body.get('person') or '').strip()
        tipo = str(body.get('tipo_solicitud') or body.get('tipo') or '').strip().upper()
        observacion = str(body.get('observacion') or '').strip()
        if not company:
            return jsonify({'error': 'No se pudo identificar la compañía.'}), 400
        if not solicitud_id or not person_dni or not tipo:
            return jsonify({'error': 'Solicitud, trabajador o tipo no indicado.'}), 400
        if not observacion:
            return jsonify({'error': 'El motivo de rechazo es obligatorio.'}), 400
        try:
            line_id = int(solicitud_id)
        except (TypeError, ValueError):
            return jsonify({'error': 'Solicitud no válida.'}), 400
        actor = _actor_flujo_vacaciones_ctx()
        ok, msg, info = rechazar_paso_ficha(
            company=company,
            person=person_dni,
            line=line_id,
            tipo_solicitud=tipo,
            approval_user=current_user.id,
            person_actor=actor['person_actor'],
            profilecode=actor['profilecode'],
            menus=actor['menus'],
            unrestricted=actor['unrestricted'],
            web_admin=actor['web_admin'],
            observacion=observacion,
        )
        if not ok:
            return jsonify({'error': msg or 'No se pudo rechazar.'}), 409
        return jsonify({'ok': True, 'message': msg, 'flujo': (info or {}).get('resumen')})
    except Exception as e:
        logging.exception('rechazar_ficha_datos_nivel')
        return jsonify({'error': f'Error al rechazar: {e}'}), 500


@app.route('/perfiles-acceso')
@login_required
def perfiles_acceso_page():
    ensure_user_session()
    return render_template('maestro_perfiles_acceso.html')


@app.route('/asignar-perfiles')
@login_required
def asignar_perfiles_page():
    ensure_user_session()
    return render_template('maestro_asignar_perfiles.html')


@app.route('/seguridad/acceso-marcador')
@login_required
def acceso_marcador():
    ensure_user_session()
    companies = get_companias_selector()
    default_company = session.get('company') or ''
    if companies and default_company:
        ids = {str(c.get('id', '')).strip() for c in companies}
        if str(default_company).strip() not in ids and companies:
            default_company = companies[0].get('id', '')
    return render_template(
        'acceso_marcador.html',
        companies=companies,
        default_company=default_company,
    )


@app.route('/api/seguridad/acceso-marcador/lista', methods=['GET'])
@login_required
def api_lista_acceso_marcador():
    cia = (request.args.get('cia') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida.", "data": []}), 400
    try:
        rows = get_lista_acceso_marcador(cia)
        data = []
        for r in rows or []:
            last_upd = r.get('biometria_last_update')
            if isinstance(last_upd, datetime):
                last_upd_fmt = last_upd.strftime('%d/%m/%Y %H:%M')
            elif isinstance(last_upd, date):
                last_upd_fmt = last_upd.strftime('%d/%m/%Y')
            else:
                last_upd_fmt = _jsonable_value(last_upd) or ''
            data.append(
                {
                    "person": _jsonable_value(r.get('person')),
                    "name": _jsonable_value(r.get('name')),
                    "pin_acceso": _jsonable_value(r.get('pin_acceso')),
                    "tiene_biometria": bool(r.get('tiene_biometria')),
                    "biometria_last_update": last_upd_fmt,
                    "biometria_status": _jsonable_value(r.get('biometria_status')),
                    "biometria_template_bytes": _jsonable_value(r.get('biometria_template_bytes')),
                }
            )
        return jsonify({"success": True, "data": data})
    except Exception as e:
        logging.exception("api_lista_acceso_marcador")
        return jsonify({"success": False, "error": str(e), "data": []}), 500


@app.route('/api/seguridad/acceso-marcador/pin', methods=['POST'])
@login_required
def api_actualizar_pin_marcador():
    body = request.get_json(silent=True) or {}
    cia = (body.get('cia') or '').strip()
    person = (body.get('person') or '').strip()
    pin = (body.get('pin') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida."}), 400
    if not person:
        return jsonify({"success": False, "error": "Indique el trabajador."}), 400
    if not re.fullmatch(r'\d{4}', pin):
        return jsonify({"success": False, "error": "El PIN debe tener exactamente 4 números."}), 400

    usuario = str(
        getattr(current_user, 'username', '')
        or getattr(current_user, 'id', '')
        or ''
    )[:20]
    ok, err = actualizar_pin_marcador(cia, person, pin, usuario)
    if ok:
        return jsonify({"success": True})
    return jsonify({"success": False, "error": err or 'No se pudo actualizar el PIN.'}), 400


@app.route('/api/seguridad/acceso-marcador/biometria', methods=['DELETE'])
@login_required
def api_eliminar_biometria_marcador():
    body = request.get_json(silent=True) or {}
    cia = (body.get('cia') or '').strip()
    person = (body.get('person') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida."}), 400
    if not person:
        return jsonify({"success": False, "error": "Indique el trabajador."}), 400

    usuario = str(
        getattr(current_user, 'username', '')
        or getattr(current_user, 'id', '')
        or ''
    )[:20]
    ok, err = eliminar_biometria_marcador(cia, person, usuario)
    if ok:
        return jsonify({"success": True})
    return jsonify({"success": False, "error": err or 'No se pudo eliminar la biometría.'}), 400


@app.route('/api/alertas/lista', methods=['GET'])
@login_required
def api_lista_alertas():
    cia = (request.args.get('cia') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida.", "data": []}), 400
    try:
        rows = get_lista_envio_alertas(cia)
        data = [
            {
                "person": _jsonable_value(r.get("person")),
                "name": _jsonable_value(r.get("name")),
                "email": _jsonable_value(r.get("email")),
                "recibe_alertas": bool(r.get("recibe_alertas")),
            }
            for r in (rows or [])
        ]
        return jsonify({"success": True, "data": data})
    except Exception as e:
        logging.exception("api_lista_alertas")
        return jsonify({"success": False, "error": str(e), "data": []}), 500


@app.route('/api/alertas/recibe', methods=['POST'])
@login_required
def api_actualizar_recibe_alerta():
    body = request.get_json(silent=True) or {}
    cia = (body.get('cia') or '').strip()
    person = (body.get('person') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida."}), 400
    if not person:
        return jsonify({"success": False, "error": "Indique el trabajador."}), 400
    raw_recibe = body.get('recibe_alertas')
    if isinstance(raw_recibe, str):
        recibe = raw_recibe.strip().lower() in ('1', 'true', 'yes', 'on', 'si', 'sí')
    else:
        recibe = bool(raw_recibe)

    usuario = str(
        getattr(current_user, 'username', '')
        or getattr(current_user, 'id', '')
        or ''
    )[:20]

    ok, err = actualizar_recibe_alertas(cia, person, recibe, usuario)
    if ok:
        return jsonify({"success": True})
    return jsonify({"success": False, "error": err or 'No se pudo actualizar.'}), 400


@app.route('/api/alertas/enviar_prueba', methods=['POST'])
@login_required
def api_enviar_prueba_alerta():
    """
    Envía un correo de demostración a todos los habilitados con e-mail (SMTP).
    Variables de entorno: SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD,
    SMTP_FROM (opcional, por defecto SMTP_USER), SMTP_FROM_NAME (opcional).
    """
    body = request.get_json(silent=True) or {}
    cia = (body.get('cia') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida."}), 400

    smtp_host = (os.getenv('SMTP_HOST') or 'smtp.gmail.com').strip()
    smtp_port = int((os.getenv('SMTP_PORT') or '587').strip() or '587')
    smtp_user = (os.getenv('SMTP_USER') or '').strip()
    smtp_pass = (os.getenv('SMTP_PASSWORD') or '').strip()
    from_addr = (os.getenv('SMTP_FROM') or smtp_user).strip()
    from_name = (os.getenv('SMTP_FROM_NAME') or 'Sistema de Asistencia').strip()

    if not smtp_user or not smtp_pass:
        return jsonify({
            "success": False,
            "error": "Configure SMTP_USER y SMTP_PASSWORD en el entorno (.env) para enviar correos de prueba.",
        }), 400

    destinatarios = get_destinatarios_prueba_alertas_email(cia)
    if not destinatarios:
        return jsonify({
            "success": False,
            "error": "No hay destinatarios habilitados con correo electrónico.",
        }), 400

    fecha_ayer = (datetime.now() - timedelta(days=1)).strftime('%d/%m/%Y')
    server = None
    try:
        server = smtplib.SMTP(smtp_host, smtp_port, timeout=45)
        server.starttls()
        server.login(smtp_user, smtp_pass)
        enviados = 0
        for nombre, email in destinatarios:
            safe_nombre = html.escape(str(nombre or ''))
            msg = MIMEMultipart()
            msg['From'] = f'{from_name} <{from_addr}>'
            msg['To'] = email
            msg['Subject'] = f'Recordatorio: marcación incompleta - {fecha_ayer}'
            cuerpo = f"""<html>
<body style="font-family: sans-serif; color: #334155;">
    <h2 style="color: #e11d48;">Hola, {safe_nombre}</h2>
    <p>Este es un recordatorio automático de que el día de ayer <b>({fecha_ayer})</b>
    no registró sus marcaciones completas.</p>
    <p>Por favor, recuerde marcar los cuatro tiempos (entrada, salida a almuerzo, regreso de almuerzo y salida)
    para evitar descuentos o faltas injustificadas.</p>
    <hr style="border: none; border-top: 1px solid #eee;">
    <small style="color: #64748b;">Correo de prueba generado desde el sistema de gestión de asistencia.</small>
</body>
</html>"""
            msg.attach(MIMEText(cuerpo, 'html', 'utf-8'))
            server.send_message(msg)
            enviados += 1
        return jsonify({
            "success": True,
            "mensaje": f"Se enviaron {enviados} correo(s) de prueba.",
        })
    except Exception as e:
        logging.exception("api_enviar_prueba_alerta")
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                try:
                    server.close()
                except Exception:
                    pass


@app.route('/api/horarios/guardar', methods=['POST'])
@login_required
def api_guardar_horario():
    ensure_user_session()
    data = request.get_json(silent=True) or {}
    company = (data.get('company') or data.get('cia') or '').strip()
    if not company or company not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Seleccione una compañía válida."}), 400

    nombre = (data.get('nombreHorario') or '').strip()
    if not nombre:
        return jsonify({"success": False, "error": "Indique el nombre del horario."}), 400

    tolerancia = data.get('toleranciaMinutos', data.get('tolerancia'))
    dias = data.get('dias')
    if not isinstance(dias, dict):
        return jsonify({"success": False, "error": "Datos de la grilla semanal inválidos."}), 400

    id_horario = data.get('idHorario') or data.get('id_horario')
    ok, err, new_id = guardar_horario(nombre, tolerancia, company, dias, id_horario=id_horario)
    if ok:
        return jsonify({"success": True, "id": new_id})
    return jsonify({"success": False, "error": err or "No se pudo guardar el horario."}), 500


@app.route('/gestion-marcas')
@login_required
def gestion_marcas():
    ensure_user_session()
    raw = get_companias_selector()
    companies = [{"id": str(c.get("id", "")), "name": c.get("text", "")} for c in raw if c.get("id") is not None]
    default_company = str(session.get("company") or "").strip()
    if companies and default_company:
        ids = {c["id"] for c in companies}
        if default_company not in ids:
            default_company = companies[0]["id"]
    elif companies:
        default_company = companies[0]["id"]
    else:
        default_company = ""
    photos_base = _marcas_fotos_base_url()
    return render_template(
        "marcas.html",
        companies=companies,
        default_company=default_company,
        photos_base=photos_base,
    )


@app.route("/api/marcas/listar", methods=["POST"])
@login_required
def api_listar_marcas():
    data = request.get_json(silent=True) or {}
    cia = (data.get("cia") or "").strip()
    fecha_inicio = data.get("fechaInicio") or data.get("fechaini")
    fecha_fin = data.get("fechaFin") or data.get("fechafin")
    person = (data.get("person") or "0").strip() or "0"

    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida.", "data": []}), 400
    if not fecha_inicio or not fecha_fin:
        return jsonify({"success": False, "error": "Indique fecha inicio y fin.", "data": []}), 400
    if str(fecha_inicio) > str(fecha_fin):
        return jsonify({"success": False, "error": "La fecha inicio no puede ser mayor que la fecha fin.", "data": []}), 400

    rows, err = get_listado_marcas(cia, fecha_inicio, fecha_fin, person)
    if err:
        return jsonify({"success": False, "error": err, "data": []}), 500
    return jsonify({"success": True, "data": rows})


@app.route("/api/marcas/manual", methods=["POST"])
@login_required
def api_marca_manual():
    """Registra marca manual en dbo.RegistroAsistencia."""
    ensure_user_session()
    body = request.get_json(silent=True) or {}
    cia = (body.get("cia") or "").strip()
    person = (body.get("person") or "").strip()
    fecha = (body.get("fecha") or "").strip()
    hora = (body.get("hora") or "").strip()
    motivo = (body.get("motivo") or "").strip()

    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida."}), 400
    if not person or person == "0":
        return jsonify({"success": False, "error": "Seleccione un trabajador (no use «Todos»)."}), 400
    if not fecha or not hora:
        return jsonify({"success": False, "error": "Indique fecha y hora."}), 400

    usuario = str(
        getattr(current_user, "username", None)
        or getattr(current_user, "id", None)
        or ""
    )[:20]

    ok, err = insert_registro_asistencia_manual(cia, person, fecha, hora, motivo, usuario)
    if ok:
        return jsonify({"success": True})
    return jsonify({"success": False, "error": err or "No se pudo guardar la marca manual."}), 500


@app.route("/api/marcas/inactivar", methods=["POST"])
@login_required
def api_inactivar_marca():
    """Marca un registro como inactivo (estado = I); deja de mostrarse en Gestión de Marcas."""
    ensure_user_session()
    body = request.get_json(silent=True) or {}
    cia = (body.get("cia") or "").strip()
    id_registro = body.get("idRegistro") if body.get("idRegistro") is not None else body.get("id")

    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida."}), 400
    try:
        id_registro = int(id_registro)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Registro no válido."}), 400
    if id_registro <= 0:
        return jsonify({"success": False, "error": "Registro no válido."}), 400

    usuario = str(
        getattr(current_user, "username", None)
        or getattr(current_user, "id", None)
        or ""
    )[:20]

    ok, err = inactivar_registro_asistencia(cia, id_registro, usuario)
    if ok:
        return jsonify({"success": True})
    return jsonify({"success": False, "error": err or "No se pudo inactivar la marca."}), 400


@app.route("/api/marcas/eliminar", methods=["POST"])
@login_required
def api_eliminar_marca():
    """Elimina permanentemente un registro de RegistroAsistencia."""
    ensure_user_session()
    body = request.get_json(silent=True) or {}
    cia = (body.get("cia") or "").strip()
    id_registro = body.get("idRegistro") if body.get("idRegistro") is not None else body.get("id")

    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida."}), 400
    try:
        id_registro = int(id_registro)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Registro no válido."}), 400
    if id_registro <= 0:
        return jsonify({"success": False, "error": "Registro no válido."}), 400

    ok, err = eliminar_registro_asistencia(cia, id_registro)
    if ok:
        return jsonify({"success": True})
    return jsonify({"success": False, "error": err or "No se pudo eliminar la marca."}), 400


@app.route('/api/asistencia/personas')
@login_required
def api_personas_asistencia():
    cia = (request.args.get('cia') or '').strip()
    fechaini = (request.args.get('fechaIni') or request.args.get('fechaini') or '').strip()
    fechafin = (request.args.get('fechaFin') or request.args.get('fechafin') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida.", "data": []}), 400
    if not fechaini or not fechafin:
        return jsonify({"success": False, "error": "Indique fecha inicio y fecha fin.", "data": []}), 400
    try:
        d_ini = datetime.strptime(fechaini[:10], '%Y-%m-%d').date()
        d_fin = datetime.strptime(fechafin[:10], '%Y-%m-%d').date()
    except ValueError:
        return jsonify({"success": False, "error": "Fechas no válidas.", "data": []}), 400
    if d_fin < d_ini:
        return jsonify({"success": False, "error": "La fecha fin no puede ser anterior a la fecha inicio.", "data": []}), 400

    # pyodbc + ODBC Driver for SQL Server antiguo: binding de Python date -> HYC00 "no implementado".
    # Usar datetime (inicio del día) para @fechaini / @fechafin; el SP usa CONVERT(DATE, ...).
    dt_ini = datetime.combine(d_ini, time.min)
    dt_fin = datetime.combine(d_fin, time.min)

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC [dbo].[sp_pr_selectorpersonasCA_web] @cia=?, @fechaini=?, @fechafin=?",
            (cia, dt_ini, dt_fin),
        )
        data = []
        for row in cursor.fetchall():
            ultima = getattr(row, 'ultimafecha', None)
            entry = getattr(row, 'EntryDate', None)
            cease = getattr(row, 'CeaseDate', None)
            horario = getattr(row, 'Horario', None)
            if horario is None:
                horario = getattr(row, 'horario', None)
            if isinstance(ultima, datetime):
                ultima_fmt = ultima.strftime('%d/%m/%Y %H:%M')
            elif isinstance(ultima, date):
                ultima_fmt = ultima.strftime('%d/%m/%Y 00:00')
            else:
                ultima_fmt = _jsonable_value(ultima)
            if isinstance(entry, datetime):
                entry_fmt = entry.strftime('%d/%m/%Y')
            elif isinstance(entry, date):
                entry_fmt = entry.strftime('%d/%m/%Y')
            else:
                entry_fmt = _jsonable_value(entry)
            if isinstance(cease, datetime):
                cease_fmt = cease.strftime('%d/%m/%Y')
            elif isinstance(cease, date):
                cease_fmt = cease.strftime('%d/%m/%Y')
            else:
                cease_fmt = _jsonable_value(cease)
            data.append(
                {
                    "Person": _jsonable_value(getattr(row, 'Person', None)),
                    "Name": _jsonable_value(getattr(row, 'Name', None)),
                    "Horario": _jsonable_value(horario),
                    "EntryDate": entry_fmt,
                    "CeaseDate": cease_fmt,
                    "ultimafecha": ultima_fmt,
                }
            )
        validaciones = []
        validaciones.extend(get_validaciones_marcas_sin_horario(cia, dt_ini, dt_fin))
        validaciones.extend(get_validaciones_marcas_impares(cia, dt_ini, dt_fin))
        return jsonify({"success": True, "data": data, "validaciones": validaciones})
    except Exception as e:
        logging.exception("api_personas_asistencia")
        return jsonify({"success": False, "error": str(e), "data": [], "validaciones": []}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/asistencia/selector_personas')
@login_required
def api_selector_personas():
    cia = (request.args.get('cia') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida.", "data": []}), 400

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC [dbo].[sp_pr_selectorpersonas_web] @cia = ?", (cia,))
        data = []
        for row in cursor.fetchall():
            data.append({
                "Person": _jsonable_value(getattr(row, 'Person', None)),
                "Name": _jsonable_value(getattr(row, 'Name', None)),
            })
        return jsonify({"success": True, "data": data})
    except Exception as e:
        logging.exception("api_selector_personas")
        return jsonify({"success": False, "error": str(e), "data": []}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/asistencia/procesar_individual', methods=['POST'])
@login_required
def api_procesar_individual():
    body = request.get_json(silent=True) or {}
    cia = (body.get('cia') or '').strip()
    person = (body.get('person') or '').strip()
    fecha_ini = (body.get('fechaIni') or '').strip()
    fecha_fin = (body.get('fechaFin') or '').strip()

    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida."}), 400
    if not person:
        return jsonify({"success": False, "error": "Trabajador no válido."}), 400
    if not fecha_ini or not fecha_fin:
        return jsonify({"success": False, "error": "Indique fecha inicio y fin."}), 400
    if fecha_fin <= fecha_ini:
        return jsonify({"success": False, "error": "La fecha fin debe ser mayor que la fecha inicio."}), 400

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            EXEC [dbo].[sp_ca_procesarasistencia_web]
                @cia=?, @person=?, @fechaini=?, @fechafin=?
            """,
            (cia, person, fecha_ini, fecha_fin),
        )
        conn.commit()
        return jsonify({"success": True})
    except Exception as e:
        logging.exception("api_procesar_individual")
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/justificaciones')
@login_required
def justificaciones():
    return redirect(url_for('justificaciones_persona'))


@app.route('/procesar-asistencia')
@login_required
def procesar_asistencia():
    ensure_user_session()
    raw = get_companias_selector()
    companies = [{"id": str(c.get("id", "")), "name": c.get("text", "")} for c in raw if c.get("id") is not None]
    default_company = str(session.get("company") or "").strip()
    if companies and default_company:
        ids = {c["id"] for c in companies}
        if default_company not in ids:
            default_company = companies[0]["id"]
    elif companies:
        default_company = companies[0]["id"]
    else:
        default_company = ""
    return render_template('procesar_asistencia.html', companies=companies, default_company=default_company)


@app.route('/reporte-liquidaciones')
@login_required
def reporte_liquidaciones():
    # La página carga vacía; los filtros se llenan por JS vía APIs.
    return render_template('reporte_liquidaciones.html')


@app.route('/reporte-planilla-vertical')
@login_required
def reporte_planilla_vertical_page():
    return render_template('reporte_planilla_vertical.html')


# ==========================================
# APIS PARA SELECTORES EN CASCADA (stored procedures)
# ==========================================


@app.route('/api/selectores/companias')
@login_required
def api_companias():
    """sp_pr_selectorcompanias_web → Company, description (@cia para el resto)."""
    ensure_user_session()
    lock = _portal_effective_company_lock()
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_pr_selectorcompanias_web")
        rows = cursor.fetchall()
        data = [{"id": r.Company, "text": r.description} for r in rows]
        if lock:
            data = [d for d in data if str(d.get('id') or '').strip() == lock]
            if not data:
                data = [{"id": lock, "text": _descripcion_compania_selector(lock) or lock}]
        return jsonify(data)
    except Exception:
        logging.exception("api_companias")
        return jsonify([])
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def _ubigeo_items_from_rows(rows):
    items = []
    for r in rows or []:
        item_id = str(
            r.get('id') or r.get('localite') or r.get('col0') or ''
        ).strip()
        if not item_id and len(r) == 1:
            item_id = str(next(iter(r.values()), '') or '').strip()
        if not item_id:
            continue
        items.append({
            'id': item_id,
            'text': str(r.get('text') or item_id).strip(),
            'distrito': _jsonable_value(r.get('distrito')),
            'provincia': _jsonable_value(r.get('provincia')),
            'departamento': _jsonable_value(r.get('departamento')),
            'ubigeo': _jsonable_value(r.get('ubigeo')),
        })
    return items


def _buscar_ubigeo_cursor(cursor, cia, busqueda, top):
    cursor.execute(
        "EXEC sp_pr_selectorubigeo_web @cia=?, @busqueda=?, @top=?",
        (cia or None, busqueda, top),
    )
    return _ubigeo_items_from_rows(_dicts_first_nonempty_resultset(cursor))


@app.route('/api/selectores/ubigeo')
@app.route('/api/ficha-datos/ubigeo')
@login_required
def api_selectores_ubigeo():
    """sp_pr_selectorubigeo_web → distritos Perú (departamento / provincia / distrito)."""
    ensure_user_session()
    cia_raw = str(
        request.args.get('cia')
        or request.args.get('company')
        or _reporte_compania_usuario_logueado()
        or ''
    ).strip()
    # Softland a veces mezcla ReplicationUnit (LIMABGT) con Company (BGT).
    # Si parece un Localite/código largo, no filtrar por él.
    cia = cia_raw[:4] if cia_raw and ' ' not in cia_raw and len(cia_raw) <= 10 else ''
    if cia_raw.upper().startswith('LIMA') and cia_raw.upper() != 'BGT':
        cia = 'BGT'
    busqueda = str(request.args.get('q') or request.args.get('busqueda') or '').strip()
    try:
        top = int(request.args.get('top') or 40)
    except (TypeError, ValueError):
        top = 40
    top = max(1, min(top, 100))
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        items = _buscar_ubigeo_cursor(cursor, cia or None, busqueda, top)
        # Fallback: catálogo compartido (BGT / sin filtro) si la cia no tiene data
        if not items and cia:
            items = _buscar_ubigeo_cursor(cursor, 'BGT', busqueda, top)
        if not items and cia:
            items = _buscar_ubigeo_cursor(cursor, None, busqueda, top)
        return jsonify(items)
    except Exception:
        logging.exception('api_selectores_ubigeo cia=%s q=%s', cia_raw, busqueda)
        return jsonify([])
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/selectores/planillas')
@login_required
def api_planillas():
    """sp_pr_selectorplanillas_web @cia → payrolltype, tipoplanilla"""
    cia = request.args.get('cia')
    if not cia:
        return jsonify([])
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_pr_selectorplanillas_web @cia=?", (cia,))
        rows = cursor.fetchall()
        data = [{"id": r.payrolltype, "text": r.tipoplanilla} for r in rows]
        return jsonify(data)
    except Exception:
        logging.exception("api_planillas")
        return jsonify([])
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/selectores/procesos')
@login_required
def api_procesos():
    """sp_pr_selectorprocesos_web @cia, @payrolltype → processtype, proceso"""
    cia = request.args.get('cia')
    payrolltype = request.args.get('payrolltype')
    if not cia or not payrolltype:
        return jsonify([])
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_selectorprocesos_web @cia=?, @payrolltype=?",
            (cia, payrolltype),
        )
        rows = cursor.fetchall()
        data = [{"id": r.processtype, "text": r.proceso} for r in rows]
        return jsonify(data)
    except Exception:
        logging.exception("api_procesos")
        return jsonify([])
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/selectores/periodos')
@login_required
def api_periodos():
    """sp_pr_selectorperiodos_web @cia, @payrolltype, @processtype → period, periodo"""
    cia = request.args.get('cia')
    payrolltype = request.args.get('payrolltype')
    processtype = request.args.get('processtype')
    if not all([cia, payrolltype, processtype]):
        return jsonify([])
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_selectorperiodos_web @cia=?, @payrolltype=?, @processtype=?",
            (cia, payrolltype, processtype),
        )
        rows = cursor.fetchall()
        data = [{"id": r.period, "text": r.periodo} for r in rows]
        return jsonify(data)
    except Exception:
        logging.exception("api_periodos")
        return jsonify([])
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/selectores/trabajadores')
@login_required
def api_trabajadores():
    """sp_pr_selectorpersonas_web @cia → Person, Name"""
    ensure_user_session()
    lock_cia = _portal_effective_company_lock()
    lock_person = _portal_effective_person_lock()
    cia = request.args.get('cia')
    if lock_cia and (not cia or str(cia).strip() != lock_cia):
        return jsonify([])
    if lock_person:
        return jsonify([{
            "id": lock_person,
            "text": _nombre_persona_sesion(lock_person) or lock_person,
        }])
    if not cia:
        return jsonify([])
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_pr_selectorpersonas_web @cia=?", (cia,))
        rows = cursor.fetchall()
        data = [{"id": r.Person, "text": r.Name} for r in rows]
        return jsonify(data)
    except Exception:
        logging.exception("api_trabajadores")
        return jsonify([])
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/selectores/tipos-descanso-medico')
@login_required
def api_tipos_descanso_medico():
    """sp_pr_selectortipos_dm_web @cia → MedicalRestType, Description."""
    cia = request.args.get('cia')
    if not cia:
        return jsonify([])
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_pr_selectortipos_dm_web @cia=?", (cia,))
        col_names = [str(c[0]).strip() for c in (cursor.description or [])]
        rows = cursor.fetchall()
        data = []
        for row in rows:
            rd = _row_dict_from_columns(col_names, row)
            data.append(
                {
                    "id": rd.get("medicalresttype"),
                    "text": rd.get("description"),
                    "pdt": rd.get("pdt"),
                }
            )
        return jsonify(data)
    except Exception:
        logging.exception("api_tipos_descanso_medico")
        return jsonify([])
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/selectores/periodos-asig')
@login_required
def api_periodos_asig():
    """sp_pr_selectorperiodos_asig_web @cia [, @payrolltype] → PRPERIOD (id), description (text)."""
    ensure_user_session()
    lock = _portal_effective_company_lock()
    cia = request.args.get('cia')
    payrolltype = str(request.args.get('payrolltype') or '').strip()
    if lock and (not cia or str(cia).strip() != lock):
        return jsonify([])
    if not cia:
        return jsonify([])
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        if payrolltype:
            cursor.execute(
                "EXEC sp_pr_selectorperiodos_asig_web @cia=?, @payrolltype=?",
                (cia, payrolltype),
            )
        else:
            cursor.execute(
                "EXEC sp_pr_selectorperiodos_asig_web @cia=?",
                (cia,),
            )
        desc = cursor.description
        rows = cursor.fetchall()
        if not rows or not desc:
            return jsonify([])
        cols = [str(c[0] or '').strip().lower() for c in desc]
        data = []
        for row in rows:
            rd = {cols[i]: row[i] for i in range(len(cols))}
            pid = rd.get('prperiod')
            txt = rd.get('description')
            pid_s = str(pid).strip() if pid is not None else ''
            txt_s = str(txt).strip() if txt is not None else pid_s
            if pid_s:
                data.append({"id": pid_s, "text": txt_s})
        return jsonify(data)
    except Exception:
        logging.exception("api_periodos_asig")
        return jsonify([])
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


# ==========================================
# API REPORTE ASISTENCIA
# ==========================================


_MOTIVOS_RESUMEN_ASISTENCIA = (
    'Descanso Maternidad',
    'Descanso Médico',
    'Feriado',
    'Incapacidad Temp.',
    'Invalidez Temporal',
    'Lic. Paternidad',
    'Licencia cargo civ.',
    'Licencia con goce',
    'Licencia sin goce',
    'Licencia sindical',
    'Vacaciones',
)


@app.route('/api/reportes/resumen-motivos')
@login_required
def api_reporte_resumen_motivos():
    """Motivos posibles del Resumen de Asistencia para la compañía."""
    cia = (request.args.get('cia') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify([])

    motivos = set(_MOTIVOS_RESUMEN_ASISTENCIA)
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT DISTINCT LTRIM(RTRIM(motivo))
            FROM ResumenAsistencia
            WHERE Company = ?
              AND NULLIF(LTRIM(RTRIM(motivo)), '') IS NOT NULL
            """,
            (cia,),
        )
        for row in cursor.fetchall():
            texto = str(row[0] or '').strip()
            if texto:
                motivos.add(texto)
        cursor.execute(
            """
            SELECT DISTINCT LEFT(LTRIM(RTRIM(Descripcion)), 20)
            FROM CA_TipoJustificacion
            WHERE NULLIF(LTRIM(RTRIM(Descripcion)), '') IS NOT NULL
            """
        )
        for row in cursor.fetchall():
            texto = str(row[0] or '').strip()
            if texto:
                motivos.add(texto)
    except Exception:
        logging.exception("api_reporte_resumen_motivos")
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass
    return jsonify(sorted(motivos, key=lambda s: s.lower()))


@app.route('/api/reportes/resumen-asistencia', methods=['POST'])
@login_required
def api_reporte_resumen_asistencia():
    """sp_ca_ReporteResumenAsistencia_web @cia, @fechaini, @fechafin, @person."""
    body = request.get_json(silent=True) or {}
    cia = (body.get('cia') or '').strip()
    fechaini = (body.get('fechaini') or '').strip()
    fechafin = (body.get('fechafin') or '').strip()
    person = (body.get('person') or '0').strip() or '0'

    if not cia:
        return jsonify({"error": "Seleccione una compañía."}), 400
    if not fechaini or not fechafin:
        return jsonify({"error": "Debe indicar fecha inicio y fecha fin."}), 400

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_ca_ReporteResumenAsistencia_web @cia=?, @fechaini=?, @fechafin=?, @person=?",
            (cia, fechaini, fechafin, person),
        )
        columns, rows = _fetch_first_nonempty_resultset(cursor)
        if not rows:
            return jsonify([])

        data = []
        for row in rows:
            item = {}
            for col, val in zip(columns, row):
                key = str(col).strip().lower()
                item[key] = _jsonable_value(val)
            data.append(item)
        return jsonify(data)
    except Exception as e:
        logging.exception("api_reporte_resumen_asistencia")
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/selectores/periodos-planilla')
@login_required
def api_periodos_planilla():
    """Periodos PR_Period por compañía (registro tardanza desde consolidado)."""
    cia = (request.args.get('cia') or '').strip()
    fechafin = (request.args.get('fechafin') or '').strip()
    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"data": [], "default_period": None})
    result = get_periodos_planilla_por_compania(cia, fechafin)
    return jsonify(result)


@app.route('/api/planillas/registro-tardanza', methods=['POST'])
@login_required
def api_registro_tardanza_planilla():
    body = request.get_json(silent=True) or {}
    cia = (body.get('cia') or '').strip()
    prperiod = _normalize_pr_period(body.get('prperiod') or body.get('period'))
    fechaini = (body.get('fechaini') or '').strip()
    fechafin = (body.get('fechafin') or '').strip()
    trabajadores = body.get('trabajadores') if isinstance(body.get('trabajadores'), list) else []

    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida."}), 400
    if not prperiod:
        return jsonify({"success": False, "error": "Seleccione el periodo de planilla."}), 400
    if not fechaini or not fechafin:
        return jsonify({"success": False, "error": "Indique el rango de fechas del consolidado."}), 400
    if not trabajadores:
        return jsonify({"success": False, "error": "Seleccione al menos un trabajador."}), 400

    payload = []
    for item in trabajadores:
        if not isinstance(item, dict):
            continue
        person = str(item.get('person') or '').strip()
        if not person:
            continue
        try:
            minutos = int(item.get('minutos') or 0)
        except (TypeError, ValueError):
            return jsonify({"success": False, "error": f"Minutos inválidos para {person}."}), 400
        payload.append({"person": person, "minutos": minutos})

    if not payload:
        return jsonify({"success": False, "error": "No hay trabajadores válidos para registrar."}), 400

    usuario = str(
        getattr(current_user, 'username', '')
        or getattr(current_user, 'id', '')
        or ''
    )[:20]

    ok, err, resumen = registrar_tardanza_planilla(
        cia, prperiod, payload, usuario, fechaini=fechaini, fechafin=fechafin
    )
    if not ok:
        return jsonify({"success": False, "error": err, "resumen": resumen}), 400 if resumen else 500
    return jsonify({"success": True, "resumen": resumen})


@app.route('/api/consolidado/faltas-regularizar', methods=['GET'])
@login_required
def api_faltas_regularizar():
    """Lista días con falta de un trabajador para el modal Regularizar."""
    cia = (request.args.get('cia') or '').strip()
    person = (request.args.get('person') or '').strip()
    fechaini = (request.args.get('fechaini') or '').strip()
    fechafin = (request.args.get('fechafin') or '').strip()

    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida.", "data": []}), 400
    if not person or person == '0':
        return jsonify({"success": False, "error": "Seleccione un trabajador.", "data": []}), 400
    if not fechaini or not fechafin:
        return jsonify({"success": False, "error": "Indique fecha inicio y fin.", "data": []}), 400

    try:
        data = get_faltas_regularizar(cia, person, fechaini, fechafin)
        return jsonify({"success": True, "data": data})
    except Exception as e:
        logging.exception("api_faltas_regularizar")
        return jsonify({"success": False, "error": str(e), "data": []}), 500


@app.route('/api/consolidado/regularizar', methods=['POST'])
@login_required
def api_regularizar_faltas():
    """Crea marcas según horario para días de falta seleccionados."""
    ensure_user_session()
    body = request.get_json(silent=True) or {}
    cia = (body.get('cia') or '').strip()
    person = (body.get('person') or '').strip()
    fechas = body.get('fechas') or []
    comentario = (body.get('comentario') or '').strip()

    if not cia or cia not in _companias_permitidas_ids():
        return jsonify({"success": False, "error": "Compañía no válida."}), 400
    if not person or person == '0':
        return jsonify({"success": False, "error": "Seleccione un trabajador."}), 400
    if not isinstance(fechas, list) or not fechas:
        return jsonify({"success": False, "error": "Seleccione al menos un día."}), 400

    usuario = session.get('userid') or session.get('username') or 'WEB'
    ok, err, resumen = regularizar_faltas(cia, person, fechas, comentario, usuario)
    if not ok:
        return jsonify({"success": False, "error": err, "resumen": resumen}), 400
    return jsonify({"success": True, "resumen": resumen})


@app.route('/api/reportes/consolidado-asistencia', methods=['POST'])
@login_required
def api_reporte_consolidado_asistencia():
    """sp_ca_reporteconsolidado_web @cia, @person, @fechaini, @fechafin."""
    body = request.get_json(silent=True) or {}
    cia = (body.get('cia') or '').strip()
    fechaini = (body.get('fechaini') or '').strip()
    fechafin = (body.get('fechafin') or '').strip()
    person = (body.get('person') or '0').strip() or '0'

    if not cia:
        return jsonify({"error": "Seleccione una compañía."}), 400
    if not fechaini or not fechafin:
        return jsonify({"error": "Debe indicar fecha inicio y fecha fin."}), 400

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC [dbo].[sp_ca_reporteconsolidado_web] @cia=?, @person=?, @fechaini=?, @fechafin=?",
            (cia, person, fechaini, fechafin),
        )
        columns, rows = _fetch_first_nonempty_resultset(cursor)
        if not rows:
            return jsonify([])

        data = []
        for row in rows:
            item = {}
            for col, val in zip(columns, row):
                key = str(col).strip().lower()
                item[key] = _jsonable_value(val)
            data.append(item)
        return jsonify(data)
    except Exception as e:
        logging.exception("api_reporte_consolidado_asistencia")
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


# ==========================================
# API REPORTE PRINCIPAL
# ==========================================


@app.route('/api/reportes/promedio-liquidaciones', methods=['POST'])
@login_required
def api_reporte_promedio_liq():
    """SP_PR_ReportePromedioLiquidacion @cia, @payrolltype, @period, @person (varchar)."""
    params = _report_params_from_json(request)
    if not params:
        return jsonify([])
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC SP_PR_ReportePromedioLiquidacion @cia=?, @payrolltype=?, @period=?, @person=?",
            params,
        )
        columns, rows = _fetch_first_nonempty_resultset(cursor)
        if not rows:
            return jsonify([])
        data = [{col: _jsonable_value(val) for col, val in zip(columns, row)} for row in rows]
        return jsonify(data)
    except Exception:
        logging.exception("api_reporte_promedio_liq params=%s", params)
        return jsonify([])
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def _row_dict_lower(cursor, row):
    """Convierte una fila pyodbc en dict con claves en minúsculas."""
    if not cursor.description:
        return {}
    return {
        str(col[0]).strip().lower(): row[i]
        for i, col in enumerate(cursor.description)
    }


def _row_dict_from_columns(column_names, row):
    """Igual que _row_dict_lower pero con nombres ya capturados (tras nextset)."""
    return {
        str(column_names[i]).strip().lower(): row[i]
        for i in range(len(column_names))
    }


def _drain_all_cursor_resultsets(cursor):
    """Consume todos los lotes devueltos por un SP (SET NOCOUNT off, varios SELECT, etc.)."""
    while True:
        if cursor.description:
            try:
                cursor.fetchall()
            except Exception:
                pass
        if not cursor.nextset():
            break


def _fetch_last_query_resultset(cursor):
    """
    SPs con CREATE/INSERT/UPDATE antes del SELECT no dejan un result set en el primer lote;
    pyodbc exige no hacer fetchall() si no hay consulta. Tomamos el último lote con description.
    """
    last_cols = None
    last_rows = None
    while True:
        if cursor.description:
            last_cols = [str(c[0]).strip() for c in cursor.description]
            last_rows = cursor.fetchall()
        if not cursor.nextset():
            break
    return last_cols or [], last_rows or []


def _float_sp_cell(value):
    if value is None:
        return 0.0
    if isinstance(value, Decimal):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


@app.route('/reporte-resumen-total')
@login_required
def reporte_resumen_total():
    return render_template('reporte_resumen_total.html')


@app.route('/reporte_resumen_total', methods=['POST'])
@login_required
def reporte_resumen_total_post():
    """sp_pr_reporteplame_total_web: resumen por concepto y tipo (Mensual, Semanal, …)."""
    body = request.get_json(silent=True) or {}
    cia = (body.get('cia') or '').strip()
    payroll_type = (body.get('payroll_type') or '').strip()
    period = (body.get('period') or '').strip()

    if not cia:
        return jsonify({"error": "Seleccione una compañía."}), 400
    if not payroll_type or not period:
        return jsonify({"error": "Debe indicar tipo de planilla y periodo."}), 400

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_reporteplame_total_web @cia=?, @payrolltype=?, @period=?, @person=?",
            (cia, payroll_type, period, None),
        )
        col_names, rows = _fetch_last_query_resultset(cursor)
        resumen = []
        for row in rows:
            rd = _row_dict_from_columns(col_names, row)
            mensual = _float_sp_cell(rd.get('mensual'))
            semanal = _float_sp_cell(rd.get('semanal'))
            liquida = _float_sp_cell(rd.get('liquida'))
            vacaciones = _float_sp_cell(rd.get('vacaciones'))
            cts = _float_sp_cell(rd.get('cts'))
            grati = _float_sp_cell(rd.get('grati'))
            total_fila = mensual + semanal + liquida + vacaciones + cts + grati

            tipo_raw = rd.get('tipo')
            tipo = tipo_raw.strip() if isinstance(tipo_raw, str) else (str(tipo_raw).strip() if tipo_raw is not None else '')

            pdt_val = rd.get('pdt')
            concepto_val = rd.get('concepto')

            resumen.append(
                {
                    "tipo": tipo,
                    "pdt": '' if pdt_val is None else str(pdt_val).strip(),
                    "concepto": '' if concepto_val is None else str(concepto_val).strip(),
                    "mensual": mensual,
                    "semanal": semanal,
                    "liquida": liquida,
                    "vacaciones": vacaciones,
                    "cts": cts,
                    "grati": grati,
                    "total": total_fila,
                }
            )
        return jsonify(resumen)
    except Exception as e:
        logging.exception("reporte_resumen_total_post")
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/reporte_planilla_vertical', methods=['POST'])
@login_required
def reporte_planilla_vertical_post():
    """
    sp_pr_reporteplamevertical_web @cia, @payrolltype, @process, @period, @person.
    Cabeceras dinámicas desde xx_plamevertical2 + PR_Concept; datos desde xx_reporteplanilla.
    """
    body = request.get_json(silent=True) or {}
    cia = (body.get('cia') or '').strip()
    payroll_type = (body.get('payroll_type') or body.get('payrolltype') or '').strip()
    process = (body.get('process') or '').strip()
    period = _normalize_pr_period(body.get('period'))
    person = (body.get('person') or '0').strip() or '0'

    if not cia:
        return jsonify({"error": "Seleccione una compañía."}), 400
    if not payroll_type or not process or not period:
        return jsonify({"error": "Debe indicar tipo de planilla, proceso y periodo."}), 400

    static_headers_es = [
        'Código',
        'Nombre',
        'F.Ingreso',
        'F.Cese',
        'Cargo',
        'AFP',
        'C.Costo',
        'Cod.Costo',
        'Unidad',
        'TipoPago',
        'Perfil',
        'Horas',
        'Banco',
        'Num. Cuenta',
    ]
    static_keys = [
        'person',
        'name',
        'entrydate',
        'ceasedate',
        'position',
        'afp',
        'ccname',
        'costcenter',
        'unidad',
        'tipopago',
        'profile',
        'horas',
        'banco',
        'numcuenta',
    ]

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_reporteplamevertical_web @cia=?, @payrolltype=?, @process=?, @period=?, @person=?",
            (cia, payroll_type, process, period, person),
        )
        _drain_all_cursor_resultsets(cursor)

        cursor.execute(
            """
            SELECT DISTINCT UPPER(PR_Concept.PrintText) AS conceptname, PR_Concept.reporden
            FROM xx_plamevertical2
            INNER JOIN PR_Concept ON (
                xx_plamevertical2.conceptname = PR_Concept.Description
                AND PR_Concept.Company = ?
            )
            ORDER BY PR_Concept.reporden ASC, 1 ASC
            """,
            (cia,),
        )
        concept_rows = cursor.fetchall()
        conceptos_dinamicos = []
        for crow in concept_rows:
            cname = crow[0] if crow[0] is not None else ''
            cname = str(cname).strip()
            if cname:
                conceptos_dinamicos.append(cname)

        headers = list(static_headers_es) + conceptos_dinamicos
        num_concepts = len(conceptos_dinamicos)

        # Mismo SELECT que el SP (@grupo = 'N'): no usar SELECT * sobre la tabla,
        # porque position/costcenter almacenan IDs; el SP expone descripción y CCCode.
        concept_cols_sql = ", ".join(f"concept{str(i).zfill(2)}" for i in range(1, 66))
        sql_datos = f"""
            SELECT
                person,
                name,
                entrydate,
                ceasedate,
                (SELECT Description FROM PR_Position WHERE Position = xx_reporteplanilla.position) AS position,
                afp,
                (SELECT Description FROM AC_CostCenter WHERE CostCenter = xx_reporteplanilla.costcenter) AS ccname,
                (SELECT CCCode FROM AC_CostCenter WHERE CostCenter = xx_reporteplanilla.costcenter) AS costcenter,
                (SELECT Description FROM SY_ReplicationUnit
                 INNER JOIN SY_Person ON (SY_ReplicationUnit.ReplicationUnit = SY_Person.ReplicationUnit)
                 WHERE SY_Person.Person = xx_reporteplanilla.person) AS unidad,
                (SELECT CASE WHEN ISNULL(SY_Person.isrecruiter, 'N') = 'Y' THEN 'H' ELSE 'P' END
                 FROM sy_person WHERE person = xx_reporteplanilla.person) AS tipopago,
                (SELECT description FROM PR_AccountProfile
                 INNER JOIN PR_Employee ON (
                     PR_AccountProfile.AccountProfile = PR_Employee.AccountProfile
                     AND PR_AccountProfile.company = ?
                     AND PR_Employee.Person = xx_reporteplanilla.person)) AS profile,
                (SELECT SUM(hourday) FROM PR_REGISTERHOUR
                 WHERE period = ? AND Company = ? AND person = xx_reporteplanilla.person) AS horas,
                CASE WHEN (
                    SELECT ShortName FROM PR_ProcessType
                    WHERE Company = ? AND ProcessType = ?
                ) = 'CTS' THEN (
                    SELECT name FROM ERP_Bank
                    INNER JOIN PR_Employee ON (
                        ERP_Bank.Bank = PR_Employee.CTSBank
                        AND ERP_Bank.company = ?
                        AND PR_Employee.Person = xx_reporteplanilla.person)
                ) ELSE (
                    SELECT name FROM ERP_Bank
                    INNER JOIN PR_Employee ON (
                        ERP_Bank.Bank = PR_Employee.SalaryBank
                        AND ERP_Bank.company = ?
                        AND PR_Employee.Person = xx_reporteplanilla.person)
                ) END AS banco,
                CASE WHEN (
                    SELECT ShortName FROM PR_ProcessType
                    WHERE Company = ? AND ProcessType = ?
                ) = 'CTS' THEN (
                    SELECT CTSAccount FROM PR_Employee
                    WHERE PR_Employee.Person = xx_reporteplanilla.person AND PR_Employee.Company = ?
                ) ELSE (
                    SELECT salaryaccount FROM PR_Employee
                    WHERE PR_Employee.Person = xx_reporteplanilla.person AND PR_Employee.Company = ?
                ) END AS numcuenta,
                {concept_cols_sql}
            FROM xx_reporteplanilla
            ORDER BY name
        """
        params_datos = (
            cia,
            period,
            cia,
            cia,
            process,
            cia,
            cia,
            cia,
            process,
            cia,
            cia,
        )
        cursor.execute(sql_datos, params_datos)
        desc = cursor.description
        if not desc:
            return jsonify({"headers": headers, "data": []})
        col_names = [str(c[0]).strip().lower() for c in desc]
        rows = cursor.fetchall()

        resultado = []
        for row in rows:
            rd = {col_names[i]: row[i] for i in range(len(col_names))}
            fila = []
            for key in static_keys:
                fila.append(_jsonable_value(rd.get(key)))
            for i in range(num_concepts):
                cn = f"concept{str(i + 1).zfill(2)}"
                fila.append(_float_sp_cell(rd.get(cn)))
            resultado.append(fila)

        return jsonify({"headers": headers, "data": resultado})
    except Exception as e:
        logging.exception("reporte_planilla_vertical_post")
        return jsonify({"error": str(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


# --- Perfiles de acceso / Asignar perfiles (mismo modelo WEB_* de Planillas) ---

def _xlastuser_id():
    return str(getattr(current_user, 'id', '') or session.get('login_userid') or '')[:20]


def _sp_error_message(exc):
    err = str(exc)
    if 'RAISERROR' in err or '50000' in err:
        parts = err.split(']')
        if len(parts) > 1:
            err = parts[-1].strip(" ()'\"")
    return err


def _dicts_first_nonempty_resultset(cursor):
    while True:
        if cursor.description:
            cols = [str(c[0]).strip() for c in cursor.description]
            rows = cursor.fetchall()
            if rows:
                out = []
                for row in rows:
                    rd = {}
                    for i, cname in enumerate(cols):
                        key = (cname or f"col{i}").lower()
                        rd[key] = row[i]
                    out.append(rd)
                return out
        if not cursor.nextset():
            break
    return []


def _require_perfiles_acceso_admin(menu_code='perfiles_acceso'):
    from web_access import session_can_menu
    if not current_user.is_authenticated:
        return False
    if session.get('web_access_unrestricted'):
        return True
    if session_can_menu(session, menu_code):
        return True
    return session_can_menu(session, 'perfiles_acceso') or session_can_menu(session, 'asignar_perfiles')


def _merge_menus_asistencia_con_otros(profilecode, menus_asistencia_csv):
    """
    Al guardar desde Asistencia, conserva menús de Planillas del mismo perfil
    (hm_quimica comparte WEB_*). Solo reemplaza el subconjunto de Asistencia.
    """
    from web_access import ASISTENCIA_MENU_CODES

    nuevos = [
        m.strip() for m in str(menus_asistencia_csv or '').split(',')
        if m.strip() and m.strip() in ASISTENCIA_MENU_CODES
    ]
    otros = []
    if profilecode:
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT MenuCode
                FROM WEB_AccessProfileMenu
                WHERE ProfileCode = ?
                """,
                (profilecode,),
            )
            for row in cursor.fetchall():
                code = str(row[0] or '').strip()
                if code and code not in ASISTENCIA_MENU_CODES:
                    otros.append(code)
        except Exception:
            logging.exception("_merge_menus_asistencia_con_otros profile=%s", profilecode)
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass
    merged = []
    seen = set()
    for code in otros + nuevos:
        if code not in seen:
            seen.add(code)
            merged.append(code)
    return ','.join(merged)


@app.route('/api/perfiles-acceso/menus', methods=['POST'])
@login_required
def api_perfiles_acceso_menus():
    from web_access import ASISTENCIA_MENU_CODES

    if not _require_perfiles_acceso_admin('perfiles_acceso'):
        return jsonify({"error": "No tiene permiso para administrar perfiles."}), 403
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_web_listar_menu_options_web")
        rows = _dicts_first_nonempty_resultset(cursor)
        return jsonify({
            "rows": [
                {
                    "menucode": _jsonable_value(r.get('menucode')),
                    "title": _jsonable_value(r.get('title')),
                    "parentcode": _jsonable_value(r.get('parentcode')),
                    "sortorder": _jsonable_value(r.get('sortorder')),
                }
                for r in rows
                if str(r.get('menucode') or '').strip() in ASISTENCIA_MENU_CODES
            ]
        })
    except Exception as e:
        logging.exception("api_perfiles_acceso_menus")
        return jsonify({"error": _sp_error_message(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/perfiles-acceso/perfiles/listado', methods=['POST'])
@login_required
def api_perfiles_acceso_listado():
    if not _require_perfiles_acceso_admin('perfiles_acceso'):
        return jsonify({"error": "No tiene permiso para administrar perfiles."}), 403
    body = request.get_json(silent=True) or {}
    busqueda = str(body.get('busqueda') or '').strip()
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_web_listar_access_profiles_web @busqueda=?",
            (busqueda or None,),
        )
        rows = _dicts_first_nonempty_resultset(cursor)
        return jsonify({
            "rows": [
                {
                    "profilecode": _jsonable_value(r.get('profilecode')),
                    "name": _jsonable_value(r.get('name')),
                    "flagadmin": _jsonable_value(r.get('flagadmin')),
                    "menus": _jsonable_value(r.get('menus')),
                    "usuarios": _jsonable_value(r.get('usuarios')),
                }
                for r in rows
            ]
        })
    except Exception as e:
        logging.exception("api_perfiles_acceso_listado")
        return jsonify({"error": _sp_error_message(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/perfiles-acceso/perfiles/obtener', methods=['POST'])
@login_required
def api_perfiles_acceso_obtener():
    from web_access import ASISTENCIA_MENU_CODES

    if not _require_perfiles_acceso_admin('perfiles_acceso'):
        return jsonify({"error": "No tiene permiso para administrar perfiles."}), 403
    body = request.get_json(silent=True) or {}
    profilecode = str(body.get('profilecode') or '').strip().upper()
    if not profilecode:
        return jsonify({"error": "Indique el perfil."}), 400
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_web_obtener_access_profile_web @profilecode=?",
            (profilecode,),
        )
        perfil_rows = []
        menu_rows = []
        if cursor.description:
            cols = [str(c[0]).strip().lower() for c in cursor.description]
            for row in cursor.fetchall():
                perfil_rows.append({cols[i]: row[i] for i in range(len(cols))})
        if cursor.nextset() and cursor.description:
            cols = [str(c[0]).strip().lower() for c in cursor.description]
            for row in cursor.fetchall():
                menu_rows.append({cols[i]: row[i] for i in range(len(cols))})
        perfil = perfil_rows[0] if perfil_rows else {}
        return jsonify({
            "perfil": {
                "profilecode": _jsonable_value(perfil.get('profilecode')),
                "name": _jsonable_value(perfil.get('name')),
                "flagadmin": _jsonable_value(perfil.get('flagadmin')),
            },
            "menus": [
                {
                    "menucode": _jsonable_value(m.get('menucode')),
                    "title": _jsonable_value(m.get('title')),
                    "parentcode": _jsonable_value(m.get('parentcode')),
                    "selected": _jsonable_value(m.get('selected')),
                }
                for m in menu_rows
                if str(m.get('menucode') or '').strip() in ASISTENCIA_MENU_CODES
            ],
        })
    except Exception as e:
        logging.exception("api_perfiles_acceso_obtener")
        return jsonify({"error": _sp_error_message(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/perfiles-acceso/perfiles/guardar', methods=['POST'])
@login_required
def api_perfiles_acceso_guardar():
    if not _require_perfiles_acceso_admin('perfiles_acceso'):
        return jsonify({"error": "No tiene permiso para administrar perfiles."}), 403
    body = request.get_json(silent=True) or {}
    modo = str(body.get('modo') or 'I').strip().upper()
    profilecode = str(body.get('profilecode') or '').strip().upper()
    name = str(body.get('name') or '').strip()
    menus_in = str(body.get('menus') or '').strip()
    if not profilecode or not name:
        return jsonify({"error": "Indique código y nombre."}), 400
    menus = _merge_menus_asistencia_con_otros(
        profilecode if modo == 'U' else None,
        menus_in,
    )
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_web_guardar_access_profile_web "
            "@modo=?, @profilecode=?, @name=?, @menus=?, @xlastuser=?",
            (modo, profilecode, name, menus or None, _xlastuser_id()),
        )
        rows = _dicts_first_nonempty_resultset(cursor)
        conn.commit()
        _load_web_access_into_session()
        row = rows[0] if rows else {}
        return jsonify({
            "ok": True,
            "profilecode": _jsonable_value(row.get('profilecode')),
            "mensaje": _jsonable_value(row.get('mensaje')) or "Perfil guardado.",
        })
    except Exception as e:
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        logging.exception("api_perfiles_acceso_guardar")
        return jsonify({"error": _sp_error_message(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/perfiles-acceso/perfiles/eliminar', methods=['POST'])
@login_required
def api_perfiles_acceso_eliminar():
    if not _require_perfiles_acceso_admin('perfiles_acceso'):
        return jsonify({"error": "No tiene permiso para administrar perfiles."}), 403
    body = request.get_json(silent=True) or {}
    profilecode = str(body.get('profilecode') or '').strip().upper()
    if not profilecode:
        return jsonify({"error": "Indique el perfil."}), 400
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_web_eliminar_access_profile_web @profilecode=?",
            (profilecode,),
        )
        rows = _dicts_first_nonempty_resultset(cursor)
        conn.commit()
        row = rows[0] if rows else {}
        return jsonify({
            "ok": True,
            "profilecode": _jsonable_value(row.get('profilecode')),
            "mensaje": _jsonable_value(row.get('mensaje')) or "Perfil eliminado.",
        })
    except Exception as e:
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        logging.exception("api_perfiles_acceso_eliminar")
        return jsonify({"error": _sp_error_message(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/perfiles-acceso/usuarios/listado', methods=['POST'])
@login_required
def api_perfiles_acceso_usuarios_listado():
    if not _require_perfiles_acceso_admin('asignar_perfiles'):
        return jsonify({"error": "No tiene permiso para asignar perfiles."}), 403
    body = request.get_json(silent=True) or {}
    busqueda = str(body.get('busqueda') or '').strip()
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_web_listar_usuarios_access_web @busqueda=?",
            (busqueda or None,),
        )
        rows = _dicts_first_nonempty_resultset(cursor)
        return jsonify({
            "rows": [
                {
                    "userid": _jsonable_value(r.get('userid')),
                    "nombre": _jsonable_value(r.get('nombre')),
                    "profilecode": _jsonable_value(r.get('profilecode')),
                    "profilename": _jsonable_value(r.get('profilename')),
                    "flagadmin": _jsonable_value(r.get('flagadmin')),
                }
                for r in rows
            ]
        })
    except Exception as e:
        logging.exception("api_perfiles_acceso_usuarios_listado")
        return jsonify({"error": _sp_error_message(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@app.route('/api/perfiles-acceso/usuarios/asignar', methods=['POST'])
@login_required
def api_perfiles_acceso_usuarios_asignar():
    if not _require_perfiles_acceso_admin('asignar_perfiles'):
        return jsonify({"error": "No tiene permiso para asignar perfiles."}), 403
    body = request.get_json(silent=True) or {}
    userid = str(body.get('userid') or '').strip()
    profile_raw = body.get('profilecode')
    profilecode = str(profile_raw).strip().upper() if profile_raw not in (None, '') else None
    if not userid:
        return jsonify({"error": "Indique el usuario."}), 400
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_web_asignar_user_access_profile_web "
            "@userid=?, @profilecode=?, @xlastuser=?",
            (userid, profilecode, _xlastuser_id()),
        )
        rows = _dicts_first_nonempty_resultset(cursor)
        conn.commit()
        if userid.lower() == str(session.get('login_userid') or current_user.id or '').lower():
            _load_web_access_into_session(userid)
        row = rows[0] if rows else {}
        return jsonify({
            "ok": True,
            "userid": _jsonable_value(row.get('userid')),
            "profilecode": _jsonable_value(row.get('profilecode')),
            "mensaje": _jsonable_value(row.get('mensaje')) or "Asignación guardada.",
        })
    except Exception as e:
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        logging.exception("api_perfiles_acceso_usuarios_asignar")
        return jsonify({"error": _sp_error_message(e)}), 500
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


# --- Rutas legacy (intranet): recuperar desde control de versiones al implementar Planillas ---
#
# @app.route('/datos-personales') → datos_personales
# @app.route('/resumen-ausencias') → resumen_ausencias
# @app.route('/solicitud-permisos') → solicitud_permisos
# @app.route('/documentos-personales') → documentos_personales
# @app.route('/descargar-archivo/<filename>') → descargar_archivo
# @app.route('/solicitudes-pendientes') → solicitudes_pendientes
# @app.route('/api/eventos') → api_eventos
# Helpers: fetch_pdf_file, get_sftp_client; imports: requests, paramiko, pdfkit, pyodbc, openpyxl, sendgrid, etc.

if __name__ == '__main__':
    port = int(os.getenv('FLASK_PORT', '5000'))
    app.run(debug=True, host='0.0.0.0', port=port)

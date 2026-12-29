import os
import re
import pyodbc
import platform
from flask_login import UserMixin
from dotenv import load_dotenv

# Cargar variables de entorno desde .env
load_dotenv()


def _use_db_router():
    """Enrutamiento por USUARIOS_ROUTER_CA (hm_planillas)."""
    val = (os.getenv('SQL_USE_DB_ROUTER') or 'Y').strip().upper()
    return val not in ('N', '0', 'NO', 'FALSE')


def get_router_database():
    return (os.getenv('SQL_ROUTER_DATABASE') or 'hm_planillas').strip()


def get_client_database_from_session():
    try:
        from flask import has_request_context, session
        if has_request_context():
            db = (session.get('client_database') or '').strip()
            if db:
                return db
    except Exception:
        pass
    return None


def persist_client_database(database):
    try:
        from flask import has_request_context, session
        if has_request_context() and database:
            session['client_database'] = str(database).strip()
    except Exception:
        pass


def _login_username_for_router():
    """UserID de login para USUARIOS_ROUTER_CA."""
    try:
        from flask import has_request_context, session
        if has_request_context():
            login_uid = (session.get('login_userid') or '').strip()
            if login_uid:
                return login_uid
    except Exception:
        pass
    try:
        from flask_login import current_user
        if current_user.is_authenticated:
            un = str(getattr(current_user, 'id', '') or '').strip()
            if un:
                return un
    except Exception:
        pass
    return ''


def _resolve_routed_database():
    db = get_client_database_from_session()
    if db:
        return db
    username = _login_username_for_router()
    if username:
        db = resolve_client_database(username)
        if db:
            persist_client_database(db)
            return db
    return None


def bind_client_database_for_request():
    """En cada request autenticado fija la BD activa según usuario."""
    if not _use_db_router():
        return
    try:
        from flask_login import current_user
        if not current_user.is_authenticated:
            return
        username = _login_username_for_router()
        if not username:
            return
        db = resolve_client_database(username)
        if db:
            persist_client_database(db)
    except Exception as e:
        print(f"Error en bind_client_database_for_request: {e}")


def get_active_database(*, required=False):
    """BD activa de la sesión actual."""
    if _use_db_router():
        db = _resolve_routed_database()
        if db:
            return db
        msg = (
            'No se pudo resolver la base de datos del cliente desde USUARIOS_ROUTER_CA. '
            'Cierre sesión y vuelva a ingresar.'
        )
        if required:
            raise ValueError(msg)
        return ''
    db = (os.getenv('SQL_DATABASE') or '').strip()
    if db:
        return db
    if required:
        raise ValueError('No hay SQL_DATABASE configurada (modo local sin enrutador).')
    return ''


def resolve_client_database(username):
    """
    Resuelve la BD del usuario desde hm_planillas.USUARIOS_ROUTER_CA.
    """
    username = (username or '').strip()
    if not username:
        return None
    if not _use_db_router():
        return (os.getenv('SQL_DATABASE') or '').strip() or None

    conn = None
    try:
        conn = DatabaseConfig.get_connection(database=get_router_database())
        cursor = conn.cursor()
        cursor.execute(
            "SELECT base_datos_name FROM USUARIOS_ROUTER_CA WHERE usuario = ?",
            (username,),
        )
        row = cursor.fetchone()
        if row and row[0]:
            return str(row[0]).strip()
        return None
    except Exception as e:
        print(f"Error en resolve_client_database: {e}")
        return None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def _db_connection_target(database):
    """
    (servidor, usuario, clave) para una base de datos.

    Por defecto usa SQL_SERVER / SQL_USER / SQL_PASSWORD.
    Una base puede vivir en otra instancia definiendo SQL_SERVER_<BD>
    (ej. SQL_SERVER_HM_ATILIO=IP,1435). SQL_USER_<BD> y SQL_PASSWORD_<BD>
    son opcionales. Si la instancia propia falla no se recurre a la general.
    """
    server = os.getenv('SQL_SERVER')
    username = os.getenv('SQL_USER')
    password = os.getenv('SQL_PASSWORD')

    suffix = re.sub(r'[^A-Z0-9_]', '_', (database or '').strip().upper())
    if suffix:
        own_server = (os.getenv(f'SQL_SERVER_{suffix}') or '').strip()
        if own_server:
            server = own_server
            username = os.getenv(f'SQL_USER_{suffix}') or username
            password = os.getenv(f'SQL_PASSWORD_{suffix}') or password
    return server, username, password


class DatabaseConfig:
    """Configuración de conexión a SQL Server"""
    
    @staticmethod
    def get_connection_string(database=None):
        """Construye la cadena de conexión a SQL Server"""
        # server = '179.61.14.224,1433'
        # database = 'hm_ultra2'
        # username = 'sa'
        # password = 'HMplanillas2020'

        database = (database or '').strip()
        if not database and not _use_db_router():
            database = (os.getenv('SQL_DATABASE') or '').strip()
        server, username, password = _db_connection_target(database)


        print(f"DEBUG: Intentando conectar a SERVER: {server} | DB: {database}")
        

        if platform.system() == 'Windows':
            driver = '{SQL Server}'
           
        else:
           driver = 'ODBC Driver 17 for SQL Server'

        print(f"DEBUG: Intentando conectar a [{server}] usando el driver: {driver}")

        connection_string = (
            f'DRIVER={driver};'
            f'SERVER={server};'
            f'DATABASE={database};'
            f'UID={username};'
            f'PWD={password};'
            'Encrypt=no;'
            'TrustServerCertificate=yes;' # <--- ESTO EVITA EL ERROR 53 EN MUCHOS CASOS
            'Connection Timeout=10;'
        )

           
        
        return connection_string
    
    @staticmethod
    def get_connection(database=None):
        """Crea y retorna una conexión a SQL Server"""
        database = (database or get_active_database(required=True) or '').strip()
        if not database:
            raise ValueError(
                'No hay base de datos configurada para esta conexión. '
                'Con enrutador activo use USUARIOS_ROUTER_CA; en local defina SQL_DATABASE.'
            )
        try:
            conn = pyodbc.connect(DatabaseConfig.get_connection_string(database=database))
            return conn
        except Exception as e:
            print(f"Error al conectar con SQL Server: {e}")
            raise


def get_db_connection(database=None):
    """Conexión pyodbc reutilizable (APIs, reportes)."""
    if database is None:
        database = get_active_database(required=True)
    return DatabaseConfig.get_connection(database=database)


def _is_admin_service_login(userid, database):
    """
    Usuario de servicio adminquimica en hm_quimica: entra sin SY_Person / PR_Employee.
    """
    return (
        str(userid or '').strip().lower() == 'adminquimica'
        and str(database or '').strip().lower() == 'hm_quimica'
    )


def _admin_service_session_defaults():
    """company/person por defecto cuando no hay persona asociada."""
    return {
        'company': 'BGT',
        # '0' evita reconsultar en cada request (ensure_user_session trata '' como vacío)
        'person': '0',
        'nombres': 'Administrador',
        'primerapellido': '',
        'segundoapellido': '',
        'email': None,
    }


class User(UserMixin):
    """Clase de usuario para Flask-Login"""
    
    def __init__(self, user_id, username, email=None, nombre=None):
        self.id = user_id
        self.username = username
        self.email = email
        self.nombre = nombre
    
    @staticmethod
    def validate_user(username, password):
        """
        Valida las credenciales del usuario contra la base de datos
        
        Args:
            username: Nombre de usuario
            password: Contraseña del usuario
            
        Returns:
            User object si las credenciales son válidas, None en caso contrario
        """
        username = (username or '').strip()
        password = password or ''
        if not username:
            return None

        target_db = resolve_client_database(username)
        if not target_db:
            print(f"DEBUG: Usuario '{username}' no encontrado en USUARIOS_ROUTER_CA")
            return None

        try:
            conn = DatabaseConfig.get_connection(database=target_db)
            cursor = conn.cursor()

            # adminquimica @ hm_quimica: solo SY_User + PasswordWeb (+ perfil web)
            if _is_admin_service_login(username, target_db):
                cursor.execute(
                    """
                    SELECT u.UserID
                    FROM SY_User u
                    INNER JOIN SY_UserProfile up ON up.UserID = u.UserID
                    WHERE u.UserID = ? AND u.PasswordWeb = ?
                    """,
                    (username, password),
                )
                row = cursor.fetchone()
                cursor.close()
                conn.close()
                print(f"DEBUG: Login servicio adminquimica en {target_db}: {'OK' if row else 'FAIL'}")
                if row:
                    persist_client_database(target_db)
                    return User(username, username, None, 'Administrador')
                return None

            # Query para validar usuario y contraseña
            # Ajusta el nombre de la tabla y columnas según tu esquema
            query = """
                SELECT 
                u.UserID,
                p.Name,
                p.email,
                p.Name
            FROM SY_User u
            INNER JOIN SY_Person p ON p.UserID = u.UserID 
            INNER JOIN PR_Employee E on (p.Person = e.Person and e.Status = 'N')
            INNER JOIN SY_Company c ON (E.Company = c.Company)
            INNER JOIN SY_UserProfile up ON up.UserID = u.UserID
            INNER JOIN PR_mapping2 M on (c.Company = M.company)
            WHERE u.UserID = ? AND u.PasswordWeb = ?
            """
            
            cursor.execute(query, (username, password))
            row = cursor.fetchone()
            
            cursor.close()
            conn.close()

            print(f"DEBUG: Intentando login con usuario: '{username}'")
            
            if row:
                user_id, username_db, email, nombre = row
                persist_client_database(target_db)
                return User(user_id, username_db, email, nombre)
            
            return None
            
        except Exception as e:
            print(f"Error al validar usuario: {e}")
            return None
    
    @staticmethod
    def get_user_by_id(user_id):
        """
        Obtiene un usuario por su ID
        
        Args:
            user_id: ID del usuario
            
        Returns:
            User object si existe, None en caso contrario
        """
        try:
            active_db = ''
            try:
                active_db = get_active_database() or ''
            except Exception:
                active_db = ''
            if not active_db:
                active_db = resolve_client_database(user_id) or ''

            # adminquimica @ hm_quimica: no depende de SY_Person
            if _is_admin_service_login(user_id, active_db):
                conn = DatabaseConfig.get_connection(database=active_db)
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT u.UserID
                    FROM SY_User u
                    INNER JOIN SY_UserProfile up ON up.UserID = u.UserID
                    WHERE u.UserID = ?
                    """,
                    (user_id,),
                )
                row = cursor.fetchone()
                cursor.close()
                conn.close()
                if row:
                    persist_client_database(active_db)
                    return User(user_id, user_id, None, 'Administrador')
                return None

            conn = DatabaseConfig.get_connection()
            cursor = conn.cursor()
            query = """
              SELECT 
                u.UserID,
                p.Name,
                p.email,
                p.Name
            FROM SY_User u
            INNER JOIN SY_Person p ON p.UserID = u.UserID 
            INNER JOIN PR_Employee E on (p.Person = e.Person and e.Status = 'N')
            INNER JOIN SY_Company c ON (E.Company = c.Company)
            INNER JOIN SY_UserProfile up ON up.UserID = u.UserID
            INNER JOIN PR_mapping2 M on (c.Company = M.company)
            WHERE u.UserID = ?  
            """
            
            cursor.execute(query, (user_id,))
            row = cursor.fetchone()
            
            cursor.close()
            conn.close()
            
            if row:
                user_id_db, username, email, nombre = row
                return User(user_id_db, username, email, nombre)
            
            return None
            
        except Exception as e:
            print(f"Error al obtener usuario: {e}")
            return None


def get_datos_usuario_web(userid):
    """
    Ejecuta el SP sp_pr_datosusuario_web y retorna los datos del usuario.

    Args:
        userid: UserID / código de acceso (ej: current_user.id)

    Returns:
        dict con las columnas del SP o None si no hay resultado.
        Incluye entre otros: primerapellido, segundoapellido, nombres, TipoDocumento,
        NroDocumento, LugarNacimiento, FechaNacimiento, TelefonoFijo, Movil, email,
        Direccion, distrito, provincia, departamento, Fotografia, company, person,
        NivelInstruccion, Institucion, carrera, tipoempleado, FechaIngreso, tipocontrato,
        Regimenenpension, cussp, AsignacionFamiliar, Afpmixta, cargo, BancoSalario, etc.
    """
    cols_fallback = [
        'primerapellido', 'segundoapellido', 'nombres', 'TipoDocumento', 'NroDocumento',
        'LugarNacimiento', 'FechaNacimiento', 'TelefonoFijo', 'Movil', 'email', 'Direccion',
        'distrito', 'provincia', 'departamento', 'Fotografia', 'company', 'person',
        'NivelInstruccion', 'Institucion', 'carrera', 'tipoempleado', 'FechaIngreso',
        'tipocontrato', 'Regimenenpension', 'cussp', 'AsignacionFamiliar', 'Afpmixta',
        'BancoSalario', 'CuentaSalario', 'BancoCTS', 'CuentaCTS'
    ]
    try:
        active_db = ''
        try:
            active_db = get_active_database() or ''
        except Exception:
            active_db = ''

        # Servicio adminquimica: sin SY_Person → defaults de sesión
        if _is_admin_service_login(userid, active_db):
            print(f'Buscando datos para: {userid} (login servicio → defaults)')
            return _admin_service_session_defaults()

        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_pr_datosusuario_web ?", (userid,))
        row = cursor.fetchone()
        columns = [c[0] for c in cursor.description] if cursor.description else cols_fallback
        cursor.close()
        conn.close()

        print(f'Buscando datos para: {userid}')

        if not row:
            return None
        return dict(zip(columns, row))
    except Exception as e:
        print(f"Error en get_datos_usuario_web: {e}")
        return None


def cambiar_password(userid, clave_ant, clave_nueva):
    """
    Llama al SP sp_pr_CambiarPassword_web
    Retorna: (True, "mensaje") si es OK, o (False, "Mensaje de error") si es KO.
    """
    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_CambiarPassword_web @userid=?, @clave_ant=?, @clave_nueva=?",
            (userid, clave_ant, clave_nueva)
        )
        # El SP hace UPDATE y luego SELECT; el driver puede devolver primero "rows affected".
        # Saltar a la result set del SELECT si fetchone falla con "No results".
        row = None
        try:
            row = cursor.fetchone()
        except Exception as e:
            if "No results" in str(e) and "not a query" in str(e):
                if cursor.nextset():
                    row = cursor.fetchone()
        cursor.close()
        if row:
            # SP devuelve: col0=resultado ('OK'/'KO'), col1=Mensaje
            resultado = (row[0] or '').strip().upper() if len(row) > 0 else ''
            mensaje = (row[1] or '').strip() if len(row) > 1 else ''
            if resultado == 'OK':
                conn.commit()
                return True, "Contraseña actualizada correctamente."
            return False, mensaje or "Error al cambiar la contraseña."
        return False, "Error desconocido al procesar la solicitud."
    except Exception as e:
        print(f"Error en cambiar_password: {e}")
        import traceback
        traceback.print_exc()
        return False, f"Error: {str(e)}"
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_vacaciones_detalle(company, person):
    """Obtiene el detalle de vacaciones ejecutando sp_pr_vacacionesperson_web"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_pr_vacacionesperson_web @cia=?, @person=?", (company, person))
        
        # Obtener nombres de columnas
        columns = [column[0] for column in cursor.description]
        # Convertir a lista de diccionarios
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]
        
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error en get_vacaciones_detalle: {e}")
        return []


def get_ausencias_detalle(company, person):
    """Obtiene el detalle de ausencias ejecutando sp_pr_ausenciasperson_web"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_pr_ausenciasperson_web @cia=?, @person=?", (company, person))
        
        columns = [column[0] for column in cursor.description]
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]
        
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error en get_ausencias_detalle: {e}")
        return []


def _fecha_a_date(val):
    """Convierte valor de BD a date."""
    if val is None:
        return None
    if hasattr(val, 'date') and callable(getattr(val, 'date')):
        return val.date()
    if hasattr(val, 'isoformat'):
        from datetime import date as date_type
        return date_type.fromisoformat(str(val).split(' ')[0])
    return None


# Paleta de colores distintos por motivo de ausencia (evitar verde vacaciones y naranja feriado)
PALETA_AUSENCIAS = [
    '#722f37',  # marrón
    '#0d9488',  # teal
    '#1e40af',  # azul
    '#b45309',  # ámbar
    '#6b21a8',  # púrpura
    '#be185d',  # rosa
    '#0369a1',  # sky
    '#0f766e',  # teal oscuro
    '#4f46e5',  # índigo
    '#9d174d',  # rosa oscuro
    '#7c2d12',  # marrón oscuro
    '#6366f1',  # violeta
]


def _expandir_rango_a_dias(start_date, end_date):
    """Genera (start, end) por cada día del rango [start_date, end_date] inclusive. end en formato exclusivo (día siguiente)."""
    from datetime import timedelta
    if start_date is None or end_date is None:
        return []
    if start_date > end_date:
        return []
    out = []
    d = start_date
    while d <= end_date:
        start_str = d.isoformat()
        next_d = d + timedelta(days=1)
        end_str = next_d.isoformat()
        out.append((start_str, end_str))
        d = next_d
    return out


def get_eventos_calendario(company, person_id):
    """Obtiene vacaciones y ausencias para mostrar en el calendario. Expande rangos a un evento por día para que se vea cada día en la vista anual."""
    try:
        from datetime import timedelta
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        eventos = []

        # Ausencias (sp_pr_ausenciasperson_web: MotivoAusencia, FechaInicio, FechaFin, Dias, Tipo, Solicitud) — un evento por día, color único por motivo
        try:
            cursor.execute("EXEC sp_pr_ausenciasperson_web @cia=?, @person=?", (company, person_id))
            if cursor.description:
                columns = [c[0] for c in cursor.description]
                rows_ausencia = []
                for row in cursor.fetchall():
                    d = dict(zip(columns, row))
                    motivo = (d.get('MotivoAusencia') or d.get('title') or 'Ausencia').strip()
                    start = d.get('FechaInicio') or d.get('start')
                    end = d.get('FechaFin') or d.get('end')
                    if start and end:
                        rows_ausencia.append((motivo, start, end))
                motivos_unicos = sorted(set(m[0] for m in rows_ausencia))
                color_por_motivo = {m: PALETA_AUSENCIAS[i % len(PALETA_AUSENCIAS)] for i, m in enumerate(motivos_unicos)}
                for motivo, start, end in rows_ausencia:
                    start_d = _fecha_a_date(start)
                    end_d = _fecha_a_date(end)
                    color = color_por_motivo.get(motivo, PALETA_AUSENCIAS[0])
                    for start_str, end_str in _expandir_rango_a_dias(start_d, end_d):
                        eventos.append({
                            'title': motivo,
                            'start': start_str,
                            'end': end_str,
                            'tipo': 'ausencia',
                            'backgroundColor': color,
                            'borderColor': color,
                            'extendedProps': {'tipo': 'ausencia', 'motivo': motivo}
                        })
        except Exception as ex:
            print(f"Error obteniendo ausencias para calendario: {ex}")

        # Vacaciones (SP sp_pr_vacacionesperson_web: FechaInicio, FechaFin, Dias, anio, Solicitud) — un evento por día
        try:
            cursor.execute("EXEC sp_pr_vacacionesperson_web @cia=?, @person=?", (company, person_id))
            if cursor.description:
                columns = [c[0] for c in cursor.description]
                for row in cursor.fetchall():
                    d = dict(zip(columns, row))
                    start = d.get('FechaInicio') or d.get('start')
                    end = d.get('FechaFin') or d.get('end')
                    if start and end:
                        start_d = _fecha_a_date(start)
                        end_d = _fecha_a_date(end)
                        for start_str, end_str in _expandir_rango_a_dias(start_d, end_d):
                            eventos.append({'title': 'VAC', 'start': start_str, 'end': end_str, 'tipo': 'vacacion', 'extendedProps': {'tipo': 'vacacion'}})
        except Exception as ex:
            print(f"Error obteniendo vacaciones para calendario: {ex}")

        # Formatear fechas para JSON y asignar colores (ausencias ya tienen color por motivo)
        for ev in eventos:
            ev['start'] = ev['start'].isoformat() if hasattr(ev['start'], 'isoformat') else ev['start']
            ev['end'] = ev['end'].isoformat() if hasattr(ev['end'], 'isoformat') else ev['end']
            if ev.get('tipo') == 'vacacion':
                ev['backgroundColor'] = '#10b981'
                ev['borderColor'] = '#059669'
            elif ev.get('tipo') != 'ausencia':
                ev['backgroundColor'] = '#722f37'
                ev['borderColor'] = ev['backgroundColor']

        cursor.close()
        conn.close()
        return eventos
    except Exception as e:
        print(f"Error en get_eventos_calendario: {e}")
        return []


def get_feriados():
    """Obtiene los feriados desde SY_Holiday para mostrarlos en el calendario."""
    from datetime import date, timedelta
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT HolidayDate as fecha, Description as motivo FROM SY_Holiday")
        rows = cursor.fetchall()
        cursor.close()
        conn.close()
        feriados = []
        for row in rows:
            fecha = row[0]
            motivo = (row[1] or 'Feriado').strip()
            if not fecha:
                continue
            try:
                d = fecha.date() if hasattr(fecha, 'date') and callable(getattr(fecha, 'date')) else fecha
            except (AttributeError, TypeError):
                d = fecha
            start_str = d.isoformat() if hasattr(d, 'isoformat') else str(d).split(' ')[0]
            try:
                end_d = d + timedelta(days=1)
                end_str = end_d.isoformat()
            except (TypeError, AttributeError):
                end_str = start_str
            feriados.append({
                'title': motivo,
                'start': start_str,
                'end': end_str,
                'backgroundColor': '#f59e0b',
                'borderColor': '#d97706',
                'extendedProps': { 'tipo': 'feriado' }
            })
        return feriados
    except Exception as e:
        print(f"Error en get_feriados: {e}")
        return []


def get_feriados_lista():
    """Obtiene todos los feriados ordenados por fecha descendente."""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT IdFeriado, Fecha, Motivo, EsRecuperable FROM CA_Feriados ORDER BY Fecha DESC"
        )
        columns = [column[0] for column in cursor.description]
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error en get_feriados_lista: {e}")
        return []


def guardar_feriado(fecha, motivo, es_recuperable, usuario):
    """Inserta un nuevo feriado en la tabla CA_Feriados."""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO CA_Feriados (Fecha, Motivo, EsRecuperable, XLastUser, XLastDate)
            VALUES (?, ?, ?, ?, GETDATE())
            """,
            (fecha, motivo, 1 if es_recuperable else 0, usuario),
        )
        conn.commit()
        cursor.close()
        conn.close()
        return True
    except Exception as e:
        print(f"Error al guardar feriado: {e}")
        return False


def eliminar_feriado(id_feriado):
    """Elimina un feriado por su ID."""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM CA_Feriados WHERE IdFeriado = ?", (id_feriado,))
        conn.commit()
        cursor.close()
        conn.close()
        return True
    except Exception as e:
        print(f"Error al eliminar feriado: {e}")
        return False


def get_tipos_justificacion():
    """Lista de CA_TipoJustificacion ordenada por descripción."""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT CASE WHEN COL_LENGTH('dbo.CA_TipoJustificacion', 'TardeRefrigerio') IS NULL
                        THEN 0 ELSE 1 END
            """
        )
        has_refri = bool(cursor.fetchone()[0])
        if has_refri:
            cursor.execute(
                """
                SELECT IdJustificacion, Descripcion, Abreviatura,
                       EsDiaCompleto, PagaHaber, RequiereSustento,
                       ISNULL(TardeRefrigerio, 0) AS TardeRefrigerio
                FROM CA_TipoJustificacion
                ORDER BY Descripcion
                """
            )
        else:
            cursor.execute(
                """
                SELECT IdJustificacion, Descripcion, Abreviatura,
                       EsDiaCompleto, PagaHaber, RequiereSustento,
                       CAST(0 AS bit) AS TardeRefrigerio
                FROM CA_TipoJustificacion
                ORDER BY Descripcion
                """
            )
        cols = [c[0] for c in cursor.description]
        rows = [dict(zip(cols, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        return rows
    except Exception as e:
        print(f"Error en get_tipos_justificacion: {e}")
        return []


def guardar_tipo_justificacion(data, usuario):
    """
    INSERT o UPDATE en CA_TipoJustificacion.
    data: descripcion, abreviatura, esDiaCompleto, pagaHaber, requiereSustento, idJustificacion (opcional).
    usuario: texto para xlastuser (máx. 20).
    Retorna (True, None) o (False, mensaje).
    """
    if not isinstance(data, dict):
        return False, 'Datos inválidos.'

    descripcion = (data.get('descripcion') or '').strip()
    abreviatura = (data.get('abreviatura') or '').strip()[:20]
    if not descripcion:
        return False, 'La descripción es obligatoria.'

    es_dia = 1 if data.get('esDiaCompleto') else 0
    paga = 1 if data.get('pagaHaber') else 0
    req = 1 if data.get('requiereSustento') else 0
    tarde_refri = 1 if data.get('tardeRefrigerio') else 0
    user = (str(usuario) if usuario is not None else '')[:20]

    jid = data.get('idJustificacion') if data.get('idJustificacion') is not None else data.get('id')
    if jid is not None and str(jid).strip() != '':
        try:
            jid = int(jid)
        except (TypeError, ValueError):
            jid = None
    else:
        jid = None

    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT CASE WHEN COL_LENGTH('dbo.CA_TipoJustificacion', 'TardeRefrigerio') IS NULL
                        THEN 0 ELSE 1 END
            """
        )
        has_refri = bool(cursor.fetchone()[0])
        if jid is not None and jid > 0:
            if has_refri:
                cursor.execute(
                    """
                    UPDATE CA_TipoJustificacion
                    SET Descripcion = ?, Abreviatura = ?, EsDiaCompleto = ?, PagaHaber = ?,
                        RequiereSustento = ?, TardeRefrigerio = ?,
                        xlastuser = ?, xlastdate = GETDATE()
                    WHERE IdJustificacion = ?
                    """,
                    (descripcion, abreviatura or None, es_dia, paga, req, tarde_refri, user, jid),
                )
            else:
                cursor.execute(
                    """
                    UPDATE CA_TipoJustificacion
                    SET Descripcion = ?, Abreviatura = ?, EsDiaCompleto = ?, PagaHaber = ?, RequiereSustento = ?,
                        xlastuser = ?, xlastdate = GETDATE()
                    WHERE IdJustificacion = ?
                    """,
                    (descripcion, abreviatura or None, es_dia, paga, req, user, jid),
                )
            if cursor.rowcount == 0:
                cursor.close()
                conn.close()
                return False, 'No se encontró el registro a actualizar.'
        else:
            if has_refri:
                cursor.execute(
                    """
                    INSERT INTO CA_TipoJustificacion
                        (Descripcion, Abreviatura, EsDiaCompleto, PagaHaber, RequiereSustento,
                         TardeRefrigerio, xlastuser, xlastdate)
                    VALUES (?, ?, ?, ?, ?, ?, ?, GETDATE())
                    """,
                    (descripcion, abreviatura or None, es_dia, paga, req, tarde_refri, user),
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO CA_TipoJustificacion
                        (Descripcion, Abreviatura, EsDiaCompleto, PagaHaber, RequiereSustento, xlastuser, xlastdate)
                    VALUES (?, ?, ?, ?, ?, ?, GETDATE())
                    """,
                    (descripcion, abreviatura or None, es_dia, paga, req, user),
                )
        conn.commit()
        cursor.close()
        conn.close()
        return True, None
    except Exception as e:
        print(f"Error en guardar_tipo_justificacion: {e}")
        return False, str(e)


def eliminar_tipo_justificacion(id_justificacion):
    """Elimina un tipo de justificación por IdJustificacion."""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM CA_TipoJustificacion WHERE IdJustificacion = ?",
            (int(id_justificacion),),
        )
        conn.commit()
        cursor.close()
        conn.close()
        return True
    except Exception as e:
        print(f"Error en eliminar_tipo_justificacion: {e}")
        return False


def get_lista_envio_alertas(company):
    """
    Lista trabajadores con configuración de alertas (sp_pr_listaenvioalertas_web).
    Retorna filas {person, name, email, recibe_alertas}.
    """
    cia = (company or '').strip()[:4]
    if not cia:
        return []
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC [dbo].[sp_pr_listaenvioalertas_web] @cia=?", (cia,))
        cols = [c[0] for c in cursor.description]
        out = []
        for row in cursor.fetchall():
            d = dict(zip(cols, row))
            lk = {str(k).lower(): v for k, v in d.items()}
            ra = lk.get('recibealertas')
            if isinstance(ra, bytes):
                ra = bool(ra[0]) if ra else False
            else:
                ra = bool(ra) if ra is not None else True
            out.append(
                {
                    'person': str(lk.get('person') or '').strip(),
                    'name': (lk.get('name') or '') or '',
                    'email': (lk.get('email') or lk.get('e_mail') or '') or '',
                    'recibe_alertas': ra,
                }
            )
        cursor.close()
        conn.close()
        return out
    except Exception as e:
        print(f"Error en get_lista_envio_alertas: {e}")
        return []


def actualizar_recibe_alertas(company, person, recibe_alertas, usuario):
    """
    Actualiza RecibeAlertas en CA_ConfiguracionAlertas.
    Retorna (True, None) o (False, mensaje).
    """
    cia = (company or '').strip()[:4]
    pers = (person or '').strip()[:20]
    user = (str(usuario) if usuario is not None else '')[:20]
    if not cia or not pers:
        return False, 'Compañía y trabajador son obligatorios.'
    bit_val = 1 if recibe_alertas else 0
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE CA_ConfiguracionAlertas
            SET RecibeAlertas = ?, XLastUser = ?, XLastDate = GETDATE()
            WHERE Company = ? AND Person = ?
            """,
            (bit_val, user, cia, pers),
        )
        if cursor.rowcount == 0:
            cursor.close()
            conn.close()
            return False, 'No se encontró configuración de alertas para ese trabajador en la compañía indicada.'
        conn.commit()
        cursor.close()
        conn.close()
        return True, None
    except Exception as e:
        print(f"Error en actualizar_recibe_alertas: {e}")
        return False, str(e)


def get_destinatarios_prueba_alertas_email(company):
    """
    Colaboradores con RecibeAlertas = 1 y correo en SY_Person (envío de prueba SMTP).
    Retorna lista de tuplas (nombre, email) sin duplicar direcciones (minúsculas).
    """
    cia = (company or '').strip()[:4]
    if not cia:
        return []
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT p.Name, p.EMail
            FROM CA_ConfiguracionAlertas ca
            INNER JOIN SY_Person p ON ca.Person = p.Person
            WHERE ca.Company = ?
              AND ca.RecibeAlertas = 1
              AND p.EMail IS NOT NULL
              AND LTRIM(RTRIM(p.EMail)) <> ''
            """,
            (cia,),
        )
        seen = set()
        out = []
        for row in cursor.fetchall():
            name = row[0]
            email = (str(row[1]).strip() if row[1] is not None else '')
            if not email:
                continue
            key = email.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append((name, email))
        cursor.close()
        conn.close()
        return out
    except Exception as e:
        print(f"Error en get_destinatarios_prueba_alertas_email: {e}")
        return []


DIAS_HORARIO_ORDEN = [
    'Lunes', 'Martes', 'Miercoles', 'Jueves', 'Viernes', 'Sabado', 'Domingo',
]

# (clave BD, etiqueta pantalla)
DIAS_HORARIO_DISPLAY = [
    ('Lunes', 'Lunes'),
    ('Martes', 'Martes'),
    ('Miercoles', 'Miércoles'),
    ('Jueves', 'Jueves'),
    ('Viernes', 'Viernes'),
    ('Sabado', 'Sábado'),
    ('Domingo', 'Domingo'),
]


def get_companias_selector():
    """Misma fuente que sp_pr_selectorcompanias_web → lista {id, text}."""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_pr_selectorcompanias_web")
        rows = cursor.fetchall()
        cursor.close()
        conn.close()
        return [{"id": r.Company, "text": r.description} for r in rows]
    except Exception as e:
        print(f"Error en get_companias_selector: {e}")
        return []


def _valor_json_marcas(v):
    """Serializa valores de filas para respuestas JSON."""
    if v is None:
        return None
    from datetime import date, datetime as dt
    from decimal import Decimal
    if isinstance(v, dt):
        return v.isoformat(sep=' ', timespec='seconds')
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, bytes):
        try:
            return v.decode('utf-8')
        except Exception:
            return str(v)
    return v


def get_listado_marcas(cia, fecha_inicio, fecha_fin, person):
    """
    Ejecuta sp_pr_listadomarcas_web.
    Retorna (lista_de_dicts_serializables, None) o ([], mensaje_error).
    """
    if not cia or not str(cia).strip():
        return [], 'Indique la compañía.'
    if not fecha_inicio or not fecha_fin:
        return [], 'Indique fecha inicio y fecha fin.'
    pers = (str(person).strip() if person is not None else '') or '0'

    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC dbo.sp_pr_listadomarcas_web @cia=?, @Fechainicio=?, @FechaFin=?, @person=?",
            (str(cia).strip(), fecha_inicio, fecha_fin, pers),
        )
        if not cursor.description:
            cursor.close()
            conn.close()
            return [], None
        cols = [c[0] for c in cursor.description]
        out = []
        for row in cursor.fetchall():
            rd = dict(zip(cols, row))
            out.append({k: _valor_json_marcas(val) for k, val in rd.items()})
        cursor.close()
        conn.close()
        return out, None
    except Exception as e:
        print(f"Error en get_listado_marcas: {e}")
        if conn:
            try:
                conn.close()
            except Exception:
                pass
        return [], str(e)


def _fmt_fecha_advertencia_marca(valor):
    from datetime import date, datetime as dt

    if valor is None:
        return ''
    if isinstance(valor, dt):
        return valor.strftime('%d/%m/%Y')
    if isinstance(valor, date):
        return valor.strftime('%d/%m/%Y')
    s = str(valor).strip()
    if len(s) >= 10 and s[4:5] == '-' and s[7:8] == '-':
        try:
            return dt.strptime(s[:10], '%Y-%m-%d').strftime('%d/%m/%Y')
        except ValueError:
            pass
    return s


def get_validaciones_marcas_sin_horario(company, fechaini, fechafin):
    """
    Marcas activas en el rango sin asignación de horario vigente ese día.
    Retorna lista de mensajes para la ventana Procesar Asistencia.
    """
    cia = (company or '').strip()[:4]
    if not cia or not fechaini or not fechafin:
        return []

    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC [dbo].[sp_ca_validarmarcassinhorario_web] @cia=?, @fechaini=?, @fechafin=?",
            (cia, fechaini, fechafin),
        )
        if not cursor.description:
            cursor.close()
            conn.close()
            return []

        cols = [c[0] for c in cursor.description]
        por_persona = {}
        nombres = {}
        for row in cursor.fetchall():
            d = dict(zip(cols, row))
            lk = {str(k).lower(): v for k, v in d.items()}
            person = str(lk.get('person') or '').strip()
            if not person:
                continue
            name = str(lk.get('name') or '').strip()
            nombres[person] = name
            fecha_txt = _fmt_fecha_advertencia_marca(lk.get('fechamarca'))
            if not fecha_txt:
                continue
            por_persona.setdefault(person, []).append(fecha_txt)

        cursor.close()
        conn.close()

        mensajes = []
        for person in sorted(por_persona.keys(), key=lambda p: (nombres.get(p) or p).upper()):
            fechas = por_persona[person]
            fechas_unicas = []
            vistos = set()
            for f in fechas:
                if f in vistos:
                    continue
                vistos.add(f)
                fechas_unicas.append(f)
            etiqueta = f'DNI {person} — {nombres.get(person) or person}'
            if len(fechas_unicas) == 1:
                mensajes.append(
                    f'{etiqueta}: tiene marca(s) el {fechas_unicas[0]} sin horario asignado.'
                )
            else:
                mensajes.append(
                    f'{etiqueta}: tiene marca(s) sin horario asignado el {", ".join(fechas_unicas)}.'
                )
        return mensajes
    except Exception as e:
        print(f"Error en get_validaciones_marcas_sin_horario: {e}")
        if conn:
            try:
                conn.close()
            except Exception:
                pass
        return [f'No se pudieron validar horarios: {e}']


def get_validaciones_marcas_impares(company, fechaini, fechafin):
    """
    Días del rango con cantidad impar de marcas activas por trabajador.
    Retorna lista de mensajes para la ventana Procesar Asistencia.
    """
    cia = (company or '').strip()[:4]
    if not cia or not fechaini or not fechafin:
        return []

    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC [dbo].[sp_ca_validarmarcasimpares_web] @cia=?, @fechaini=?, @fechafin=?",
            (cia, fechaini, fechafin),
        )
        if not cursor.description:
            cursor.close()
            conn.close()
            return []

        cols = [c[0] for c in cursor.description]
        por_persona = {}
        nombres = {}
        for row in cursor.fetchall():
            d = dict(zip(cols, row))
            lk = {str(k).lower(): v for k, v in d.items()}
            person = str(lk.get('person') or '').strip()
            if not person:
                continue
            name = str(lk.get('name') or '').strip()
            nombres[person] = name
            fecha_txt = _fmt_fecha_advertencia_marca(lk.get('fechamarca'))
            if not fecha_txt:
                continue
            cantidad = lk.get('cantidadmarcas')
            try:
                cantidad = int(cantidad)
            except (TypeError, ValueError):
                cantidad = None
            por_persona.setdefault(person, []).append((fecha_txt, cantidad))

        cursor.close()
        conn.close()

        mensajes = []
        for person in sorted(por_persona.keys(), key=lambda p: (nombres.get(p) or p).upper()):
            detalles = por_persona[person]
            vistos = set()
            fechas_detalle = []
            for fecha_txt, cantidad in detalles:
                if fecha_txt in vistos:
                    continue
                vistos.add(fecha_txt)
                if cantidad is not None:
                    fechas_detalle.append(f'{fecha_txt} ({cantidad} marca{"s" if cantidad != 1 else ""})')
                else:
                    fechas_detalle.append(fecha_txt)
            etiqueta = f'DNI {person} — {nombres.get(person) or person}'
            if len(fechas_detalle) == 1:
                mensajes.append(
                    f'{etiqueta}: cantidad impar de marcas el {fechas_detalle[0]}.'
                )
            else:
                mensajes.append(
                    f'{etiqueta}: cantidad impar de marcas el {", ".join(fechas_detalle)}.'
                )
        return mensajes
    except Exception as e:
        print(f"Error en get_validaciones_marcas_impares: {e}")
        if conn:
            try:
                conn.close()
            except Exception:
                pass
        return [f'No se pudieron validar marcas impares: {e}']


def _parse_fecha_hora_marca_manual(fecha_str, hora_str):
    """Combina fecha (YYYY-MM-DD) y hora (HH:MM o HH:MM:SS) en datetime."""
    from datetime import datetime

    if not fecha_str or not str(fecha_str).strip():
        raise ValueError("Indique la fecha.")
    h = (hora_str or "").strip()
    if not h:
        raise ValueError("Indique la hora (incluya segundos si aplica).")
    if "." in h:
        h = h.split(".", 1)[0]
    parts = h.split(":")
    if len(parts) == 2:
        h = f"{parts[0].zfill(2)}:{parts[1].zfill(2)}:00"
    elif len(parts) == 3:
        h = f"{parts[0].zfill(2)}:{parts[1].zfill(2)}:{parts[2].zfill(2)}"
    fecha = str(fecha_str).strip()[:10]
    return datetime.strptime(f"{fecha} {h}", "%Y-%m-%d %H:%M:%S")


def _lookup_id_trabajador_por_person(cursor, person, company):
    """
    Obtiene IdTrabajador desde dbo.Trabajadores.
    Si no hay coincidencia, retorna 1 (valor por defecto indicado en requerimiento).
    """
    person = str(person).strip()
    company_cmp = str(company).strip()[:4] if company else ""
    try:
        cursor.execute(
            """
            SELECT TOP 1 IdTrabajador
            FROM dbo.Trabajadores
            WHERE LTRIM(RTRIM(CAST(Person AS VARCHAR(50)))) = ?
              AND LTRIM(RTRIM(CAST(company AS CHAR(4)))) = ?
            """,
            (person, company_cmp),
        )
        row = cursor.fetchone()
        if row and row[0] is not None:
            return int(row[0])
    except Exception:
        pass
    try:
        cursor.execute(
            """
            SELECT TOP 1 IdTrabajador
            FROM dbo.Trabajadores
            WHERE LTRIM(RTRIM(CAST(Person AS VARCHAR(50)))) = ?
            """,
            (person,),
        )
        row = cursor.fetchone()
        if row and row[0] is not None:
            return int(row[0])
    except Exception:
        pass
    return 1


def insert_registro_asistencia_manual(cia, person, fecha_str, hora_str, motivo, xlastuser):
    """
    Inserta una marca manual en dbo.RegistroAsistencia.
    RutaFoto NULL, flagmanual 'Y', MotivoManual según usuario.
    IdTrabajador: lookup por Person/company; si no existe fila, 1.
    """
    from datetime import datetime

    conn = None
    try:
        fh = _parse_fecha_hora_marca_manual(fecha_str, hora_str)
    except ValueError as e:
        return False, str(e)

    person_db = str(person).strip()[:20] if person else ""
    if not person_db:
        return False, "Seleccione un trabajador."

    motivo_stripped = (motivo or "").strip()
    company_db = str(cia).strip()[:4].ljust(4)[:4]
    motivo_db = motivo_stripped[:255] if motivo_stripped else None
    user_db = str(xlastuser or "").strip()[:20] if xlastuser else None
    now = datetime.now().replace(microsecond=0)

    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        id_trab = _lookup_id_trabajador_por_person(
            cursor, person_db, str(cia).strip()[:4]
        )
        cursor.execute(
            """
            INSERT INTO dbo.RegistroAsistencia (
                IdTrabajador,
                FechaHoraIngreso,
                RutaFoto,
                Person,
                company,
                xlastuser,
                xlastdate,
                flagmanual,
                MotivoManual
            )
            VALUES (?, ?, NULL, ?, ?, ?, ?, 'Y', ?)
            """,
            (id_trab, fh, person_db, company_db, user_db, now, motivo_db),
        )
        conn.commit()
        cursor.close()
        conn.close()
        return True, None
    except Exception as e:
        print(f"Error en insert_registro_asistencia_manual: {e}")
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
        return False, str(e)


def inactivar_registro_asistencia(cia, id_registro, xlastuser):
    """
    Establece estado = 'I' en RegistroAsistencia (oculta la marca en el listado).
    Retorna (True, None) o (False, mensaje).
    """
    from datetime import datetime

    company_db = str(cia).strip()[:4]
    if not company_db:
        return False, "Compañía no válida."
    try:
        rid = int(id_registro)
    except (TypeError, ValueError):
        return False, "Registro no válido."
    user_db = str(xlastuser or "").strip()[:20] if xlastuser else None
    now = datetime.now().replace(microsecond=0)

    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE dbo.RegistroAsistencia
            SET estado = 'I',
                xlastuser = ?,
                xlastdate = ?
            WHERE IdRegistro = ?
              AND estado = 'A'
              AND (
                    LTRIM(RTRIM(ISNULL(company, ''))) = ?
                 OR NULLIF(LTRIM(RTRIM(company)), '') IS NULL
              )
            """,
            (user_db, now, rid, company_db),
        )
        if cursor.rowcount == 0:
            cursor.close()
            conn.close()
            return False, "No se encontró la marca activa o ya fue inactivada."
        conn.commit()
        cursor.close()
        conn.close()
        return True, None
    except Exception as e:
        print(f"Error en inactivar_registro_asistencia: {e}")
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
        return False, str(e)


def eliminar_registro_asistencia(cia, id_registro):
    """
    Elimina permanentemente un registro de RegistroAsistencia.
    Retorna (True, None) o (False, mensaje).
    """
    company_db = str(cia).strip()[:4]
    if not company_db:
        return False, "Compañía no válida."
    try:
        rid = int(id_registro)
    except (TypeError, ValueError):
        return False, "Registro no válido."

    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            DELETE FROM dbo.RegistroAsistencia
            WHERE IdRegistro = ?
              AND (
                    LTRIM(RTRIM(ISNULL(company, ''))) = ?
                 OR NULLIF(LTRIM(RTRIM(company)), '') IS NULL
              )
            """,
            (rid, company_db),
        )
        if cursor.rowcount == 0:
            cursor.close()
            conn.close()
            return False, "No se encontró la marca a eliminar."
        conn.commit()
        cursor.close()
        conn.close()
        return True, None
    except Exception as e:
        print(f"Error en eliminar_registro_asistencia: {e}")
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
        return False, str(e)


def _format_time_for_input(val):
    """Normaliza time/timedelta/datetime a 'HH:MM' para input type=time."""
    if val is None:
        return ''
    from datetime import time, timedelta, datetime as dt
    if isinstance(val, time):
        return val.strftime('%H:%M')
    if isinstance(val, dt):
        return val.strftime('%H:%M')
    if isinstance(val, timedelta):
        secs = int(val.total_seconds()) % 86400
        h = secs // 3600
        m = (secs % 3600) // 60
        return f'{h:02d}:{m:02d}'
    s = str(val).strip()
    if len(s) >= 5 and s[2] == ':':
        return s[:5]
    return s


def _bit_si(val):
    if val is None:
        return False
    if isinstance(val, bool):
        return val
    s = str(val).strip().upper()
    return s in ('1', 'Y', 'TRUE', 'T')


def get_horarios_resumen_por_compania(company):
    """Listado compacto para sidebar: IdHorario, NombreHorario, ToleranciaMinutos."""
    if company is None or str(company).strip() == '':
        return []
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT IdHorario, NombreHorario, ISNULL(ToleranciaMinutos, 0) AS ToleranciaMinutos
            FROM Horarios
            WHERE Company = ?
            ORDER BY NombreHorario
            """,
            (str(company).strip(),),
        )
        cols = [c[0] for c in cursor.description]
        out = [dict(zip(cols, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        return out
    except Exception as e:
        print(f"Error en get_horarios_resumen_por_compania: {e}")
        return []


def get_horario_detalle_api(id_horario, company):
    """
    Devuelve dict para JSON: idHorario, nombreHorario, toleranciaMinutos, dias{...}
    o None si no existe.
    """
    if not id_horario or company is None or str(company).strip() == '':
        return None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM Horarios WHERE IdHorario = ? AND Company = ?",
            (int(id_horario), str(company).strip()),
        )
        row = cursor.fetchone()
        cols = [c[0] for c in cursor.description] if cursor.description else []
        cursor.close()
        conn.close()
        if not row:
            return None
        rd = dict(zip(cols, row))

        def col(name):
            for k in rd:
                if str(k).lower() == name.lower():
                    return rd[k]
            return None

        dias = {}
        for dia in DIAS_HORARIO_ORDEN:
            dias[dia] = {
                'laborable': _bit_si(col(f'{dia}_Laborable')),
                'entrada': _format_time_for_input(col(f'{dia}_Entrada')),
                'salida': _format_time_for_input(col(f'{dia}_Salida')),
                'salidaRefri': _format_time_for_input(col(f'{dia}_SalidaRefri')),
                'entradaRefri': _format_time_for_input(col(f'{dia}_EntradaRefri')),
            }

        return {
            'idHorario': int(col('IdHorario') or 0),
            'nombreHorario': (col('NombreHorario') or '').strip() if col('NombreHorario') else '',
            'toleranciaMinutos': int(col('ToleranciaMinutos') or 0),
            'dias': dias,
        }
    except Exception as e:
        print(f"Error en get_horario_detalle_api: {e}")
        return None


def _hora_sql(val):
    """Convierte cadena de time del formulario a valor para SQL; vacío -> None."""
    s = (val or '').strip() if val is not None else ''
    if not s:
        return None
    return s


def guardar_horario(nombre_horario, tolerancia_minutos, company, dias, id_horario=None):
    """
    Inserta o actualiza un registro en Horarios.

    dias: dict con claves Lunes, Martes, Miercoles, ... cada una con:
        laborable (bool), entrada, salida, salidaRefri, entradaRefri (str o None)
    id_horario: si viene, ejecuta UPDATE para esa fila y compañía.
    Retorna (True, None, id) en éxito o (False, mensaje_error, None).
    """
    if not (nombre_horario or '').strip():
        return False, 'El nombre del horario es obligatorio.', None
    if company is None or str(company).strip() == '':
        return False, 'No hay compañía asignada.', None

    try:
        tol = int(tolerancia_minutos) if tolerancia_minutos is not None else 0
    except (TypeError, ValueError):
        tol = 0

    valores_dia = []
    for dia in DIAS_HORARIO_ORDEN:
        d = dias.get(dia) if isinstance(dias, dict) else None
        if not isinstance(d, dict):
            d = {}
        lab = bool(d.get('laborable'))
        valores_dia.extend(
            [
                1 if lab else 0,
                _hora_sql(d.get('entrada')),
                _hora_sql(d.get('salida')),
                _hora_sql(d.get('salidaRefri')),
                _hora_sql(d.get('entradaRefri')),
            ]
        )

    cols_dia = []
    for dia in DIAS_HORARIO_ORDEN:
        cols_dia.extend(
            [
                f'{dia}_Laborable',
                f'{dia}_Entrada',
                f'{dia}_Salida',
                f'{dia}_SalidaRefri',
                f'{dia}_EntradaRefri',
            ]
        )

    company_s = str(company).strip()
    nombre_s = nombre_horario.strip()

    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()

        hid = id_horario
        if hid is not None:
            try:
                hid = int(hid)
            except (TypeError, ValueError):
                hid = None
        if hid is not None and hid > 0:
            set_parts = ['NombreHorario = ?', 'ToleranciaMinutos = ?']
            params_up = [nombre_s, tol]
            for i, dia in enumerate(DIAS_HORARIO_ORDEN):
                base = i * 5
                set_parts.extend(
                    [
                        f'{dia}_Laborable = ?',
                        f'{dia}_Entrada = ?',
                        f'{dia}_Salida = ?',
                        f'{dia}_SalidaRefri = ?',
                        f'{dia}_EntradaRefri = ?',
                    ]
                )
                params_up.extend(valores_dia[base : base + 5])
            params_up.extend([hid, company_s])
            sql_up = f"UPDATE Horarios SET {', '.join(set_parts)} WHERE IdHorario = ? AND Company = ?"
            cursor.execute(sql_up, params_up)
            if cursor.rowcount == 0:
                cursor.close()
                conn.close()
                return False, 'No se encontró el horario o no pertenece a la compañía.', None
            conn.commit()
            cursor.close()
            conn.close()
            return True, None, hid

        columnas = ['NombreHorario', 'ToleranciaMinutos'] + cols_dia + ['Company']
        placeholders = ', '.join(['?'] * len(columnas))
        sql_ins = f"INSERT INTO Horarios ({', '.join(columnas)}) VALUES ({placeholders})"
        params_ins = [nombre_s, tol] + valores_dia + [company_s]
        cursor.execute(sql_ins, params_ins)
        cursor.execute("SELECT CAST(SCOPE_IDENTITY() AS int)")
        row_id = cursor.fetchone()
        new_id = int(row_id[0]) if row_id and row_id[0] is not None else None
        conn.commit()
        cursor.close()
        conn.close()
        return True, None, new_id
    except Exception as e:
        print(f"Error al guardar horario: {e}")
        return False, str(e), None


def get_tipos_documentos():
    """Obtiene la lista de tipos de documentos desde PR_tipodocWeb"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT Tipodocumento, name FROM PR_tipodocWeb")
        
        results = [{'Tipodocumento': row[0], 'name': row[1]} for row in cursor.fetchall()]
        
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error en get_tipos_documentos: {e}")
        return []


def get_filtro_periodos(company):
    """Obtiene la lista de períodos disponibles ejecutando sp_pr_FiltroPeriodos_web"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_pr_FiltroPeriodos_web @cia=?", (company,))
        
        columns = [column[0] for column in cursor.description]
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]
        
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error en get_filtro_periodos: {e}")
        return []


def get_documentos_personales(company, person, tipodoc='BOL'):
    """Obtiene la lista de documentos disponibles (boletas) para el empleado.
    
    Args:
        company: ID de la compañía
        person: ID de la persona
        tipodoc: Tipo de documento (por defecto 'BOL')
    """
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        
        cursor.execute("EXEC sp_pr_listadocumentos_web @cia=?, @person=?, @tipodoc=?", 
                      (company, person, tipodoc))
        
        columns = [column[0] for column in cursor.description]
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]
        
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error en get_documentos_personales: {e}")
        return []


def actualizar_descarga(company, person, tipodocumento, prperiod):
    """Actualiza la fecha de descarga del documento ejecutando sp_pr_Actualizardescarga_web"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_pr_Actualizardescarga_web @cia=?, @person=?, @tipodocumento=?, @prperiod=?", 
                      (company, person, tipodocumento, prperiod))
        conn.commit()
        cursor.close()
        conn.close()
        return True
    except Exception as e:
        print(f"Error en actualizar_descarga: {e}")
        return False


def registrar_comprobante_web(company, payrolltype, processtype, period, person, userid, filename, tipo='BOL'):
    """Registra el comprobante generado en PR_DocumentPerson. SP sp_pr_registrarcomprobantes_web"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_registrarcomprobantes_web @cia=?, @payrolltype=?, @processtype=?, @period=?, @person=?, @userid=?, @filename=?, @tipo=?",
            (company, payrolltype, processtype, period, person, userid, filename, tipo)
        )
        conn.commit()
        cursor.close()
        conn.close()
        return True
    except Exception as e:
        print(f"Error en registrar_comprobante_web: {e}")
        return False


def get_envio_comprobantes(company, tipodoc='BOL', prperiod=None):
    """Obtiene la lista de envío de comprobantes ejecutando sp_pr_enviocomprobantes_web"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        
        # El SP requiere el parámetro @prperiod
        # Si no se proporciona, se pasa None (el SP debería manejarlo o necesitará modificación)
        prperiod_value = prperiod if prperiod and prperiod.strip() else None
        
        cursor.execute("EXEC sp_pr_enviocomprobantes_web @cia=?, @tipodoc=?, @prperiod=?", 
                      (company, tipodoc, prperiod_value))
        
        columns = [column[0] for column in cursor.description]
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]
        
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error en get_envio_comprobantes: {e}")
        return []


def get_reporte_descargas(company, tipodoc='BOL', prperiod=None):
    """Obtiene el reporte de descargas ejecutando sp_pr_reportedescargas_web.
    Devuelve: DNI, Nombre, Correo, NombreArchivo, FechaGenera, Primeradescarga.
    """
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        prperiod_value = prperiod if prperiod and prperiod.strip() else None
        cursor.execute(
            "EXEC sp_pr_reportedescargas_web @cia=?, @tipodoc=?, @prperiod=?",
            (company, tipodoc, prperiod_value)
        )
        columns = [column[0] for column in cursor.description]
        results = []
        for row in cursor.fetchall():
            d = dict(zip(columns, row))
            # Asegurar que 'Nombre' exista para la vista (el SP devuelve SY_Person.Name as Nombre)
            if 'Nombre' not in d or d.get('Nombre') is None or str(d.get('Nombre', '')).strip() == '':
                d['Nombre'] = d.get('Name') or d.get('nombre') or ''
            results.append(d)
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error en get_reporte_descargas: {e}")
        return []


def actualizar_fecha_envio_db(company, person, tipodoc):
    """Actualiza la fecha de envío en PR_DocumentPerson"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        # Usamos GETDATE() para registrar el momento exacto del envío
        query = "UPDATE PR_DocumentPerson SET fechaenvio = GETDATE() WHERE Company = ? AND Person = ? AND Tipodocumento = ?"
        cursor.execute(query, (company, person, tipodoc))
        conn.commit()
        cursor.close()
        conn.close()
        return True
    except Exception as e:
        print(f"Error actualizando fecha de envío: {e}")
        return False


def registrar_solicitud_permiso(company, person, userid, controlyear, fechaini, fechafin, comentario):
    """Registra una solicitud de permiso ejecutando sp_pr_RegistrarSolicitudPermiso_web"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_pr_RegistrarSolicitudPermiso_web @cia=?, @person=?, @userid=?, @controlyear=?, @fechaini=?, @fechaFin=?, @comentario=?", 
                      (company, person, userid, controlyear, fechaini, fechafin, comentario))
        conn.commit()
        cursor.close()
        conn.close()
        return True
    except Exception as e:
        print(f"Error en registrar_solicitud_permiso: {e}")
        return False


def get_max_dias_vacaciones(company):
    """Obtiene el máximo de días de vacaciones desde PR_mapping2 para la company (@cia)."""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT ISNULL(DiasVacaciones,0) FROM PR_mapping2 WHERE company = ?", (company,))
        row = cursor.fetchone()
        cursor.close()
        conn.close()
        if row is not None and row[0] is not None:
            return int(row[0])
        return 30
    except Exception as e:
        print(f"Error en get_max_dias_vacaciones: {e}")
        return 30


def get_constancia_datos(company, person):
    """
    Obtiene los datos para la constancia de trabajo ejecutando sp_pr_constanciatrabajo_web
    """
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_pr_constanciatrabajo_web @person=?, @cia=?", (person, company))
        row = cursor.fetchone()
        if not row:
            cursor.close()
            conn.close()
            return None
        columns = [column[0] for column in cursor.description]
        result = dict(zip(columns, row))
        cursor.close()
        conn.close()
        return result
    except Exception as e:
        print(f"Error en get_constancia_datos: {e}")
        return None


def get_lista_solicitudes_permiso(company, person):
    """Obtiene la lista de solicitudes de permiso ejecutando sp_pr_ListarSolicitudPermiso_web"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_pr_ListarSolicitudPermiso_web @cia=?, @person=?", (company, person))
        columns = [column[0] for column in cursor.description]
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error en get_lista_solicitudes_permiso: {e}")
        return []


def get_aprobacion_solicitudes_pendientes(company, name=None, estado='P'):
    """Obtiene la lista de solicitudes ejecutando sp_pr_AprobarSolicitudesPendientes_web.
    name: filtro opcional por nombre. estado: 'P' Pendiente, 'A' Aprobado, 'T' Todos. Por defecto P."""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        name_param = (name or '').strip()
        estado_param = (estado or 'P').strip().upper()
        if estado_param not in ('P', 'A', 'T'):
            estado_param = 'P'
        cursor.execute(
            "EXEC sp_pr_AprobarSolicitudesPendientes_web @cia=?, @name=?, @estado=?",
            (company, name_param, estado_param)
        )
        columns = [column[0] for column in cursor.description]
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error en get_aprobacion_solicitudes_pendientes: {e}")
        return []


def eliminar_solicitud_permiso(company, person, line):
    """Elimina una solicitud de permiso ejecutando sp_pr_EliminarSolicitudPermiso_web"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_EliminarSolicitudPermiso_web @cia=?, @person=?, @line=?",
            (company, person, int(line))
        )
        conn.commit()
        cursor.close()
        conn.close()
        return True
    except Exception as e:
        print(f"Error en eliminar_solicitud_permiso: {e}")
        return False


def aprobar_solicitud_web(company, person, controlyear, line, userid):
    """Aprueba una solicitud ejecutando sp_pr_AprobarSolicitud_web"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_AprobarSolicitud_web @cia=?, @person=?, @controlyear=?, @line=?, @userid=?",
            (company, person, str(controlyear), int(line), userid)
        )
        conn.commit()
        cursor.close()
        conn.close()
        return True
    except Exception as e:
        print(f"Error en aprobar_solicitud_web: {e}")
        return False


def get_boleta_cabecera(company, process, payrolltype, period, person):
    """Ejecuta sp_pr_generarboleta_web para datos del encabezado"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_generarboleta_web @cia=?, @process=?, @payrolltype=?, @period=?, @person=?",
            (company, process, payrolltype, period, person)
        )
        columns = [column[0] for column in cursor.description]
        row = cursor.fetchone()
        cursor.close()
        conn.close()
        return dict(zip(columns, row)) if row else None
    except Exception as e:
        print(f"Error get_boleta_cabecera: {e}")
        return None


def get_boleta_conceptos(company, process, payrolltype, period, person, tipo):
    """
    Ejecuta los SPs de detalle según el tipo:
    tipo='I': Ingresos, tipo='D': Descuentos, tipo='A': Aportes
    """
    sp_map = {
        'I': 'sp_pr_detalleboletaingresos_web',
        'D': 'sp_pr_detalleboletadescuentos_web',
        'A': 'sp_pr_detalleboletaaportes_web'
    }
    sp_name = sp_map.get(tipo)
    if not sp_name:
        return []
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            f"EXEC {sp_name} @cia=?, @process=?, @payrolltype=?, @period=?, @person=?",
            (company, process, payrolltype, period, person)
        )
        columns = [column[0] for column in cursor.description]
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error get_boleta_conceptos ({tipo}): {e}")
        return []


def get_selector_planillas(company):
    """Obtiene tipos de planilla para el selector. SP sp_pr_selectorplanillas_web"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC sp_pr_selectorplanillas_web @cia=?", (company,))
        if cursor.description is None:
            cursor.close()
            conn.close()
            return []
        columns = [column[0] for column in cursor.description]
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error get_selector_planillas: {e}")
        return []


def get_selector_procesos(company, payrolltype):
    """Obtiene procesos para el selector. SP sp_pr_selectorprocesos_web"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_selectorprocesos_web @cia=?, @payrolltype=?",
            (company, payrolltype)
        )
        columns = [column[0] for column in cursor.description]
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error get_selector_procesos: {e}")
        return []


def get_selector_periodos(company, payrolltype, processtype):
    """Obtiene periodos para el selector. SP sp_pr_selectorperiodos_web"""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC sp_pr_selectorperiodos_web @cia=?, @payrolltype=?, @processtype=?",
            (company, payrolltype, processtype)
        )
        columns = [column[0] for column in cursor.description]
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error get_selector_periodos: {e}")
        return []


def get_listado_generar_boletas(company, payrolltype, processtype, period, name=None):
    """Obtiene listado para generar boletas. SP sp_pr_listadogenerarboletas_web (filtro opcional @name)."""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        name_val = (name or '').strip() if name is not None else ''
        cursor.execute(
            "EXEC sp_pr_listadogenerarboletas_web @cia=?, @payrolltype=?, @processtype=?, @period=?, @name=?",
            (company, payrolltype, processtype, period, name_val)
        )
        columns = [column[0] for column in cursor.description]
        results = [dict(zip(columns, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        return results
    except Exception as e:
        print(f"Error get_listado_generar_boletas: {e}")
        return []


def get_periodos_planilla_por_compania(company, fechafin=None):
    """
    Periodos de planilla (PR_Period) para selector en registro desde asistencia.
    Retorna dict: data [{id, text}], default_period (PRPeriod que contiene fechafin).
    """
    from datetime import date, datetime as dt

    cia = (company or '').strip()[:10]
    if not cia:
        return {'data': [], 'default_period': None}

    fecha_ref = None
    if fechafin:
        s = str(fechafin).strip()
        if len(s) >= 10 and s[4:5] == '-' and s[7:8] == '-':
            try:
                fecha_ref = dt.strptime(s[:10], '%Y-%m-%d').date()
            except ValueError:
                fecha_ref = None
        elif len(s) >= 8 and s[:8].isdigit():
            try:
                fecha_ref = dt.strptime(s[:8], '%Y%m%d').date()
            except ValueError:
                fecha_ref = None

    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC [dbo].[sp_ca_selectorperiodosplanilla_web] @cia=?",
            (cia,),
        )
        if not cursor.description:
            cursor.close()
            conn.close()
            return {'data': [], 'default_period': None}

        cols = [str(c[0]).strip().lower() for c in cursor.description]
        rows = []
        for row in cursor.fetchall():
            data = dict(zip(cols, row))
            pid = str(data.get('prperiod') or '').strip()
            if not pid:
                continue
            rows.append({'id': pid, 'text': pid})

        default_period = None
        if fecha_ref is not None:
            try:
                # ODBC Driver {SQL Server} antiguo: no soporta binding de Python date.
                dt_ref = dt.combine(fecha_ref, dt.min.time())
                cursor.execute(
                    """
                    SELECT TOP 1 p.PRPeriod
                    FROM PR_Period p
                    WHERE p.Company = ?
                      AND CONVERT(DATE, ?) BETWEEN CONVERT(DATE, p.DateBegin) AND CONVERT(DATE, p.DateEnd)
                    ORDER BY p.PRPeriod DESC
                    """,
                    (cia, dt_ref),
                )
                match = cursor.fetchone()
                if match:
                    default_period = str(match[0] or '').strip() or None
            except Exception as e_default:
                print(f"Error periodo por fecha fin (se omite default): {e_default}")

        cursor.close()
        conn.close()
        return {'data': rows, 'default_period': default_period}
    except Exception as e:
        print(f"Error get_periodos_planilla_por_compania: {e}")
        if conn:
            try:
                conn.close()
            except Exception:
                pass
        return {'data': [], 'default_period': None}


def _normalize_pr_period_yyyymmdd(period_raw):
    s = str(period_raw or '').strip().replace('-', '').replace('/', '')
    if len(s) >= 8 and s[:8].isdigit():
        return s[:8]
    return str(period_raw or '').strip()


def _count_dias_tardanza_rango(cursor, cia, person, fechaini, fechafin):
    """Días del rango con MinutosTarde > 0 en ResumenAsistencia."""
    cursor.execute(
        """
        SELECT COUNT(*)
        FROM ResumenAsistencia
        WHERE LTRIM(RTRIM(Company)) = LTRIM(RTRIM(?))
          AND LTRIM(RTRIM(Person)) = LTRIM(RTRIM(?))
          AND CONVERT(DATE, Fecha) >= CONVERT(DATE, ?)
          AND CONVERT(DATE, Fecha) <= CONVERT(DATE, ?)
          AND ISNULL(MinutosTarde, 0) > 0
        """,
        (str(cia).strip()[:4], str(person).strip(), fechaini, fechafin),
    )
    row = cursor.fetchone()
    try:
        return int(row[0]) if row and row[0] is not None else 0
    except (TypeError, ValueError):
        return 0


def _minutos_tardanza_para_planilla(minutos_base, dias_tardanza):
    """
    Si hay más de 6 días con tardanza en el rango, triplica los minutos.
    Solo aplica en hm_atilio; en otras BD se registran los minutos reales.
    """
    minutos = int(minutos_base or 0)
    try:
        db_name = (get_active_database(required=False) or '').strip().lower()
    except Exception:
        db_name = ''
    if db_name == 'hm_atilio' and int(dias_tardanza or 0) > 6:
        return minutos * 3
    return minutos


def registrar_tardanza_planilla(company, prperiod, trabajadores, usuario, fechaini=None, fechafin=None):
    """
    Registra minutos de tardanza (MIN_TARDANZA) en PR_EmployeeConcept por trabajador.
    Usa sp_ca_registrartardanzaplanilla_web (un llamado por trabajador).
    """
    cia = (company or '').strip()[:10]
    periodo = _normalize_pr_period_yyyymmdd(prperiod)
    user = str(usuario or '').strip()[:20] or None
    if not cia:
        return False, 'Compañía no válida.', None
    if not periodo:
        return False, 'Indique el periodo de planilla.', None
    if not isinstance(trabajadores, list) or not trabajadores:
        return False, 'Seleccione al menos un trabajador.', None

    conn = None
    insertados = 0
    actualizados = 0
    errores = []
    multiplicados = []
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()

        for item in trabajadores:
            if not isinstance(item, dict):
                continue
            person = str(item.get('person') or '').strip()
            if not person:
                continue
            try:
                minutos_base = int(item.get('minutos') or 0)
            except (TypeError, ValueError):
                errores.append({'person': person, 'name': '', 'error': 'Minutos de tardanza inválidos.'})
                continue

            dias_tardanza = 0
            minutos = minutos_base
            factor_aplicado = False
            if fechaini and fechafin:
                dias_tardanza = _count_dias_tardanza_rango(
                    cursor, cia, person, fechaini, fechafin
                )
                minutos = _minutos_tardanza_para_planilla(minutos_base, dias_tardanza)
                factor_aplicado = minutos != minutos_base and dias_tardanza > 6

            cursor.execute(
                """
                EXEC [dbo].[sp_ca_registrartardanzaplanilla_web]
                    @cia=?, @prperiod=?, @person=?, @minutos=?, @xlastuser=?
                """,
                (cia, periodo, person, minutos, user),
            )
            if not cursor.description:
                errores.append({'person': person, 'name': '', 'error': 'Sin respuesta del procedimiento.'})
                continue

            cols = [str(c[0]).strip().lower() for c in cursor.description]
            row = cursor.fetchone()
            if not row:
                errores.append({'person': person, 'name': '', 'error': 'Sin respuesta del procedimiento.'})
                continue

            data = dict(zip(cols, row))
            accion = str(data.get('accion') or '').strip().upper()
            nombre = str(data.get('name') or '').strip()
            mensaje = str(data.get('mensaje') or '').strip()

            if accion == 'I':
                insertados += 1
            elif accion == 'U':
                actualizados += 1
            else:
                errores.append({
                    'person': person,
                    'name': nombre,
                    'error': mensaje or 'No se pudo registrar.',
                })
                continue

            if factor_aplicado:
                multiplicados.append({
                    'person': person,
                    'name': nombre,
                    'diasTardanza': dias_tardanza,
                    'minutosBase': minutos_base,
                    'minutosRegistrados': minutos,
                })

            while cursor.nextset():
                pass

        conn.commit()
        resumen = {
            'insertados': insertados,
            'actualizados': actualizados,
            'errores': errores,
            'procesados': insertados + actualizados,
            'multiplicados': multiplicados,
        }
        if errores and (insertados + actualizados) == 0:
            return False, 'No se pudo registrar ningún trabajador.', resumen
        return True, None, resumen
    except Exception as e:
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        print(f"Error registrar_tardanza_planilla: {e}")
        return False, str(e), None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_faltas_regularizar(cia, person, fechaini, fechafin):
    """Días con falta pendientes de regularizar para un trabajador."""
    company = (cia or '').strip()[:4]
    person_db = (person or '').strip()
    if not company or not person_db or not fechaini or not fechafin:
        return []

    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            EXEC [dbo].[sp_ca_listarfaltasregularizar_web]
                @cia=?, @person=?, @fechaini=?, @fechafin=?
            """,
            (company, person_db, fechaini, fechafin),
        )
        if not cursor.description:
            cursor.close()
            conn.close()
            return []

        cols = [str(c[0]).strip() for c in cursor.description]
        data = []
        for row in cursor.fetchall():
            item = {}
            for i, col in enumerate(cols):
                key = col if col else f"col{i + 1}"
                val = row[i]
                if hasattr(val, 'isoformat'):
                    item[key] = val.isoformat()[:10] if 'fecha' in key.lower() else val.isoformat()
                else:
                    item[key] = val
            data.append(item)
        cursor.close()
        conn.close()
        return data
    except Exception as e:
        print(f"Error en get_faltas_regularizar: {e}")
        if conn:
            try:
                conn.close()
            except Exception:
                pass
        raise


def regularizar_faltas(cia, person, fechas, comentario, usuario):
    """
    Regulariza faltas seleccionadas: crea marcas según horario y reprocesa asistencia.
    fechas: lista de strings yyyy-mm-dd
    Retorna (ok, error, resumen dict con regularizados, fechaMin, fechaMax).
    """
    company = (cia or '').strip()[:4]
    person_db = (person or '').strip()
    if not company or not person_db:
        return False, 'Compañía o trabajador no válido.', None

    fechas_limpias = []
    for f in fechas or []:
        txt = str(f).strip()[:10]
        if txt and txt not in fechas_limpias:
            fechas_limpias.append(txt)
    if not fechas_limpias:
        return False, 'Seleccione al menos un día para regularizar.', None

    fechas_csv = ','.join(fechas_limpias)
    comentario_db = (comentario or '').strip()[:255] or None
    user_db = str(usuario or '').strip()[:20] or None

    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            EXEC [dbo].[sp_ca_regularizarfaltas_web]
                @cia=?, @person=?, @fechas=?, @comentario=?, @xlastuser=?
            """,
            (company, person_db, fechas_csv, comentario_db, user_db),
        )
        if not cursor.description:
            conn.commit()
            cursor.close()
            conn.close()
            return False, 'Sin respuesta del procedimiento de regularización.', None

        cols = [str(c[0]).strip().lower() for c in cursor.description]
        row = cursor.fetchone()
        data = dict(zip(cols, row)) if row else {}
        while cursor.nextset():
            pass
        conn.commit()
        cursor.close()
        conn.close()

        regularizados = int(data.get('regularizados') or 0)
        resumen = {
            'regularizados': regularizados,
            'fechaMin': data.get('fechamin'),
            'fechaMax': data.get('fechamax'),
        }
        if regularizados <= 0:
            return False, 'No se pudo regularizar ningún día. Verifique que sigan registrados como falta.', resumen
        return True, None, resumen
    except Exception as e:
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        print(f"Error en regularizar_faltas: {e}")
        return False, str(e), None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_lista_acceso_marcador(company):
    """
    Lista trabajadores activos con PIN y estado de biometría (sp_ca_listaaccesomarcador_web).
    Retorna filas {person, name, pin_acceso, tiene_biometria, biometria_last_update,
    biometria_status, biometria_template_bytes}.
    """
    cia = (company or '').strip()[:4]
    if not cia:
        return []
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute("EXEC [dbo].[sp_ca_listaaccesomarcador_web] @cia=?", (cia,))
        cols = [c[0] for c in cursor.description]
        out = []
        for row in cursor.fetchall():
            d = dict(zip(cols, row))
            lk = {str(k).lower(): v for k, v in d.items()}
            tiene = lk.get('tienebiometria')
            if isinstance(tiene, bytes):
                tiene = bool(tiene[0]) if tiene else False
            else:
                tiene = bool(tiene)
            out.append(
                {
                    'person': str(lk.get('person') or '').strip(),
                    'name': (lk.get('name') or '') or '',
                    'pin_acceso': str(lk.get('pinacceso') or '').strip(),
                    'tiene_biometria': tiene,
                    'biometria_last_update': lk.get('biometrialastupdate'),
                    'biometria_status': str(lk.get('biometriastatus') or '').strip(),
                    'biometria_template_bytes': lk.get('biometriatemplatebytes'),
                }
            )
        cursor.close()
        conn.close()
        return out
    except Exception as e:
        print(f"Error en get_lista_acceso_marcador: {e}")
        return []


def actualizar_pin_marcador(company, person, pin, usuario):
    """
    Actualiza pinAcceso en SY_Person (sp_ca_actualizarpinmarcador_web).
    Retorna (True, None) o (False, mensaje).
    """
    cia = (company or '').strip()[:4]
    pers = (person or '').strip()[:20]
    pin_val = (pin or '').strip()
    user = (str(usuario) if usuario is not None else '')[:20]
    if not cia or not pers:
        return False, 'Compañía y trabajador son obligatorios.'
    if not re.fullmatch(r'\d{4}', pin_val):
        return False, 'El PIN debe tener exactamente 4 números.'
    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC [dbo].[sp_ca_actualizarpinmarcador_web] @cia=?, @person=?, @pin=?, @usuario=?",
            (cia, pers, pin_val, user),
        )
        conn.commit()
        cursor.close()
        conn.close()
        return True, None
    except Exception as e:
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        print(f"Error en actualizar_pin_marcador: {e}")
        return False, str(e)
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def eliminar_biometria_marcador(company, person, usuario):
    """
    Elimina el registro biométrico en SY_Person_biometry (sp_ca_eliminarbiometriamarcador_web).
    Retorna (True, None) o (False, mensaje).
    """
    cia = (company or '').strip()[:4]
    pers = (person or '').strip()[:20]
    user = (str(usuario) if usuario is not None else '')[:20]
    if not cia or not pers:
        return False, 'Compañía y trabajador son obligatorios.'
    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "EXEC [dbo].[sp_ca_eliminarbiometriamarcador_web] @cia=?, @person=?, @usuario=?",
            (cia, pers, user),
        )
        conn.commit()
        cursor.close()
        conn.close()
        return True, None
    except Exception as e:
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        print(f"Error en eliminar_biometria_marcador: {e}")
        return False, str(e)
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


# --- Solicitud de Vacaciones (Portal Trabajador / PortalMinero) ---

def _solicitud_vacaciones_pk_column(cursor):
    """hm_safari usa Id (IDENTITY); hm_quimica usa Line (PK compuesta)."""
    cursor.execute(
        """
        SELECT CASE
            WHEN COL_LENGTH('dbo.PR_SolicitudVacaciones', 'Id') IS NOT NULL THEN 'Id'
            WHEN COL_LENGTH('dbo.PR_SolicitudVacaciones', 'Line') IS NOT NULL THEN 'Line'
            ELSE NULL
        END
        """
    )
    row = cursor.fetchone()
    return (row[0] if row else None) or 'Id'


def fecha_hoy_peru():
    """Hoy en calendario Perú (America/Lima)."""
    from datetime import datetime
    try:
        from zoneinfo import ZoneInfo
        hoy = datetime.now(ZoneInfo('America/Lima')).date()
    except Exception:
        hoy = datetime.now().date()
    return datetime(hoy.year, hoy.month, hoy.day)


def _ultima_fila_resultset_sp(cursor):
    """Última fila con datos entre varios result sets del SP."""
    row = None
    while True:
        try:
            if cursor.description:
                fetched = cursor.fetchone()
                if fetched is not None:
                    row = fetched
        except Exception as e:
            if 'No results' not in str(e) or 'not a query' not in str(e):
                raise
        try:
            if not cursor.nextset():
                break
        except Exception:
            break
    return row


def get_max_dias_vacaciones(company):
    """Tope de días por compañía (PR_mapping2.DiasVacaciones)."""
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT ISNULL(DiasVacaciones, 0) FROM PR_mapping2 WHERE company = ?",
            (str(company or '').strip(),),
        )
        row = cursor.fetchone()
        cursor.close()
        conn.close()
        if row is not None and row[0] is not None:
            return int(row[0])
        return 30
    except Exception as e:
        print(f"Error en get_max_dias_vacaciones: {e}")
        return 30


def get_historial_solicitud_vacaciones(company, person, control_year=None):
    """Lista solicitudes de vacaciones del trabajador (incluye resumen de flujo)."""
    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        pk = _solicitud_vacaciones_pk_column(cursor)
        sql = f"""
            SELECT
                {pk} AS Id, Person, Company, DateBegin, DateEnd, Days, status,
                xlastuser, xlastdate, registerdate, ApprovalDate, ApprovalUser,
                Comments, ControlYear
            FROM PR_SolicitudVacaciones
            WHERE Company = ? AND Person = ?
        """
        params = [str(company or '').strip(), str(person or '').strip()]
        if control_year:
            sql += " AND ControlYear = ?"
            params.append(str(control_year).strip())
        sql += f" ORDER BY registerdate DESC, {pk} DESC"
        cursor.execute(sql, tuple(params))
        cols = [column[0] for column in cursor.description]
        results = [dict(zip(cols, row)) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        for r in results:
            try:
                sid = int(r.get('Id'))
            except (TypeError, ValueError):
                continue
            if str(r.get('status') or '').upper() == 'P':
                asegurar_pasos_flujo_solicitud_vacaciones(
                    r.get('Company') or company, r.get('Person') or person, sid
                )
            pasos = get_pasos_flujo_solicitud_vacaciones(
                r.get('Company') or company, r.get('Person') or person, sid
            )
            r['flujo'] = resumir_estado_flujo_vacaciones(pasos, r.get('status'))
            r['pasos_flujo'] = pasos
        return results
    except Exception as e:
        print(f"Error en get_historial_solicitud_vacaciones: {e}")
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def solicitud_vacaciones_tiene_cruce(company, person, date_begin, date_end, exclude_id=None):
    """True si el rango se solapa con otra solicitud P/A del mismo trabajador."""
    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        pk = _solicitud_vacaciones_pk_column(cursor)
        sql = """
            SELECT TOP 1 1
            FROM PR_SolicitudVacaciones
            WHERE Company = ?
              AND Person = ?
              AND status IN ('P', 'A')
              AND DateBegin IS NOT NULL
              AND DateEnd IS NOT NULL
              AND CONVERT(date, DateBegin) <= CONVERT(date, ?)
              AND CONVERT(date, DateEnd) >= CONVERT(date, ?)
        """
        params = [
            str(company or '').strip(),
            str(person or '').strip(),
            str(date_end or '').strip(),
            str(date_begin or '').strip(),
        ]
        if exclude_id is not None:
            sql += f" AND {pk} <> ?"
            params.append(int(exclude_id))
        cursor.execute(sql, tuple(params))
        row = cursor.fetchone()
        cursor.close()
        conn.close()
        return row is not None
    except Exception as e:
        print(f"Error en solicitud_vacaciones_tiene_cruce: {e}")
        return True
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_rangos_solicitud_vacaciones(company, person):
    """Rangos ISO existentes (P/A) para validación en cliente."""
    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                CONVERT(varchar(10), DateBegin, 23),
                CONVERT(varchar(10), DateEnd, 23)
            FROM PR_SolicitudVacaciones
            WHERE Company = ?
              AND Person = ?
              AND status IN ('P', 'A')
              AND DateBegin IS NOT NULL
              AND DateEnd IS NOT NULL
            ORDER BY DateBegin
            """,
            (str(company or '').strip(), str(person or '').strip()),
        )
        rangos = []
        for row in cursor.fetchall():
            ini = str(row[0] or '').strip()
            fin = str(row[1] or '').strip()
            if ini and fin:
                rangos.append({'begin': ini, 'end': fin})
        cursor.close()
        conn.close()
        return rangos
    except Exception as e:
        print(f"Error en get_rangos_solicitud_vacaciones: {e}")
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def registrar_solicitud_vacaciones(company, person, date_begin, date_end, days, comments, control_year, user_id):
    """Inserta solicitud con estado Pendiente (P). Compatible Id / Line."""
    if solicitud_vacaciones_tiene_cruce(company, person, date_begin, date_end):
        return False
    conn = None
    try:
        cia = str(company or '').strip()
        per = str(person or '').strip()
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        pk = _solicitud_vacaciones_pk_column(cursor)
        new_id = None
        if pk == 'Line':
            cursor.execute(
                """
                SELECT ISNULL(MAX(Line), 0) + 1
                FROM PR_SolicitudVacaciones
                WHERE Company = ? AND Person = ?
                """,
                (cia, per),
            )
            next_line = int((cursor.fetchone() or [1])[0] or 1)
            cursor.execute(
                """
                INSERT INTO PR_SolicitudVacaciones (
                    Person, Company, Line, DateBegin, DateEnd, Days, status,
                    xlastuser, xlastdate, registerdate, Comments, ControlYear
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, CONVERT(varchar(19), GETDATE(), 120), GETDATE(), ?, ?)
                """,
                (
                    per, cia, next_line, date_begin, date_end, int(days), 'P',
                    str(user_id or '').strip()[:20],
                    (comments or '').strip()[:255],
                    str(control_year or '').strip()[:4],
                ),
            )
            new_id = next_line
        else:
            cursor.execute(
                """
                INSERT INTO PR_SolicitudVacaciones (
                    Person, Company, DateBegin, DateEnd, Days, status,
                    xlastuser, xlastdate, registerdate, Comments, ControlYear
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, CONVERT(varchar(19), GETDATE(), 120), GETDATE(), ?, ?)
                """,
                (
                    per, cia, date_begin, date_end, int(days), 'P',
                    str(user_id or '').strip()[:20],
                    (comments or '').strip()[:255],
                    str(control_year or '').strip()[:4],
                ),
            )
            cursor.execute("SELECT CAST(SCOPE_IDENTITY() AS INT)")
            row_id = cursor.fetchone()
            new_id = int(row_id[0]) if row_id and row_id[0] is not None else None
        if new_id is not None:
            crear_pasos_flujo_solicitud_vacaciones(cia, per, new_id, cursor=cursor)
        conn.commit()
        cursor.close()
        conn.close()
        return True
    except Exception as e:
        print(f"Error en registrar_solicitud_vacaciones: {e}")
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def eliminar_solicitud_vacaciones(company, person, solicitud_id):
    """Elimina solicitud pendiente (solo status P) y sus pasos de flujo."""
    conn = None
    try:
        sid = int(solicitud_id)
        cia = str(company or '').strip()
        per = str(person or '').strip()
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        pk = _solicitud_vacaciones_pk_column(cursor)
        # Solo si ningún nivel aprobó aún
        if _wf_tablas_listas(cursor):
            if _wf_tiene_tipo_solicitud(cursor):
                cursor.execute(
                    """
                    SELECT COUNT(*) FROM dbo.WF_SolicitudPaso
                    WHERE Company = ? AND Person = ? AND Line = ?
                      AND TipoSolicitud = 'VACACIONES' AND Estado = 'A'
                    """,
                    (cia, per, sid),
                )
            else:
                cursor.execute(
                    """
                    SELECT COUNT(*) FROM dbo.WF_SolicitudPaso
                    WHERE Company = ? AND Person = ? AND Line = ? AND Estado = 'A'
                    """,
                    (cia, per, sid),
                )
            if int((cursor.fetchone() or [0])[0] or 0) > 0:
                return False
            if _wf_tiene_tipo_solicitud(cursor):
                cursor.execute(
                    """
                    DELETE FROM dbo.WF_SolicitudPaso
                    WHERE Company = ? AND Person = ? AND Line = ? AND TipoSolicitud = 'VACACIONES'
                    """,
                    (cia, per, sid),
                )
            else:
                cursor.execute(
                    """
                    DELETE FROM dbo.WF_SolicitudPaso
                    WHERE Company = ? AND Person = ? AND Line = ?
                    """,
                    (cia, per, sid),
                )
        cursor.execute(
            f"""
            DELETE FROM PR_SolicitudVacaciones
            WHERE {pk} = ?
              AND Company = ?
              AND Person = ?
              AND status = 'P'
            """,
            (sid, cia, per),
        )
        deleted = cursor.rowcount > 0
        conn.commit()
        cursor.close()
        conn.close()
        return deleted
    except Exception as e:
        print(f"Error en eliminar_solicitud_vacaciones: {e}")
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def consultar_saldo_vacaciones_solicitud(company, person, control_year, fecha=None):
    """
    sp_pr_consultasaldovacaciones (@company, @date, @person, @controlyear).
    """
    cia = str(company or '').strip()
    per = str(person or '').strip()
    cy = str(control_year or '').strip()
    if not cia or not per or len(cy) != 4 or not cy.isdigit():
        return 0.0
    fecha_consulta = fecha if fecha is not None else fecha_hoy_peru()
    # Driver ODBC antiguo: preferir string YYYYMMDD
    if hasattr(fecha_consulta, 'strftime'):
        fecha_param = fecha_consulta.strftime('%Y%m%d')
    else:
        fecha_param = str(fecha_consulta).replace('-', '')[:8]
    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            'EXEC sp_pr_consultasaldovacaciones @company=?, @date=?, @person=?, @controlyear=?',
            (cia, fecha_param, per, cy),
        )
        row = _ultima_fila_resultset_sp(cursor)
        cursor.close()
        conn.close()
        if not row:
            return 0.0
        try:
            saldo = float(row[0] or 0)
        except (TypeError, ValueError):
            saldo = 0.0
        return max(saldo, 0.0)
    except Exception as e:
        print(f'Error en consultar_saldo_vacaciones_solicitud: {e}')
        return 0.0
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_resumen_solicitud_vacaciones(company, person, control_year, dias_totales=30):
    """Días consumidos/solicitados (A+P) del ejercicio."""
    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT ISNULL(SUM(ISNULL(Days, 0)), 0)
            FROM PR_SolicitudVacaciones
            WHERE Company = ?
              AND Person = ?
              AND ControlYear = ?
              AND status IN ('P', 'A')
            """,
            (str(company or '').strip(), str(person or '').strip(), str(control_year).strip()),
        )
        row = cursor.fetchone()
        cursor.close()
        conn.close()
        usados = int(row[0] or 0) if row else 0
        total = int(dias_totales or 30)
        return {"total": total, "consumidos": usados, "disponibles": max(total - usados, 0)}
    except Exception as e:
        print(f"Error en get_resumen_solicitud_vacaciones: {e}")
        total = int(dias_totales or 30)
        return {"total": total, "consumidos": 0, "disponibles": total}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def extraer_drive_file_id_sustento_vacaciones(comments):
    """Extrae file_id de Drive guardado en Comments (prefijo SUSTENTO_DRIVE:)."""
    raw = str(comments or '').strip()
    prefix = 'SUSTENTO_DRIVE:'
    if raw.upper().startswith(prefix):
        return raw[len(prefix):].strip()
    return ''


def _clave_solicitud_vacaciones(person, solicitud_id):
    return f"{str(person or '').strip()}|{str(solicitud_id or '').strip()}"


def obtener_sustento_drive_ids_por_solicitudes(company, solicitudes):
    """
    Mapa { 'person|id': drive_file_id } para solicitudes aprobadas con sustento.
    solicitudes: iterable de (person, solicitud_id) o solo ids (legacy Id).
    """
    pares = []
    for item in solicitudes or []:
        if isinstance(item, (tuple, list)) and len(item) >= 2:
            person = str(item[0] or '').strip()
            try:
                sid = int(item[1])
            except (TypeError, ValueError):
                continue
            if person:
                pares.append((person, sid))
        else:
            try:
                sid = int(item)
            except (TypeError, ValueError):
                continue
            pares.append(('', sid))
    if not pares:
        return {}

    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        pk = _solicitud_vacaciones_pk_column(cursor)
        cia = str(company or '').strip()
        out = {}
        for person, sid in pares:
            if pk == 'Line':
                if not person:
                    continue
                cursor.execute(
                    """
                    SELECT Comments
                    FROM PR_SolicitudVacaciones
                    WHERE Company = ? AND Person = ? AND Line = ? AND status = 'A'
                    """,
                    (cia, person, sid),
                )
            else:
                cursor.execute(
                    """
                    SELECT Person, Comments
                    FROM PR_SolicitudVacaciones
                    WHERE Company = ? AND Id = ? AND status = 'A'
                    """,
                    (cia, sid),
                )
            row = cursor.fetchone()
            if not row:
                continue
            if pk == 'Line':
                fid = extraer_drive_file_id_sustento_vacaciones(row[0])
                if fid:
                    out[_clave_solicitud_vacaciones(person, sid)] = fid
            else:
                person_row = str(row[0] or person or '').strip()
                fid = extraer_drive_file_id_sustento_vacaciones(row[1] if len(row) > 1 else '')
                if fid:
                    out[_clave_solicitud_vacaciones(person_row, sid)] = fid
                    out[sid] = fid
        cursor.close()
        conn.close()
        return out
    except Exception as e:
        print(f'Error en obtener_sustento_drive_ids_por_solicitudes: {e}')
        return {}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def obtener_drive_file_id_sustento_vacaciones(solicitud_id, company, person=None):
    """file_id de Drive para una solicitud aprobada con sustento, o cadena vacía."""
    try:
        sid = int(solicitud_id)
    except (TypeError, ValueError):
        return ''
    person = str(person or '').strip()
    m = obtener_sustento_drive_ids_por_solicitudes(company, [(person, sid)] if person else [sid])
    if person:
        return str(m.get(_clave_solicitud_vacaciones(person, sid)) or '').strip()
    return str(m.get(sid) or '').strip()


def aprobar_solicitud_vacaciones_con_sustento(solicitud_id, company, approval_user, drive_file_id, person=None,
                                              person_actor=None, profilecode=None, menus=None,
                                              unrestricted=False, web_admin=False):
    """
    Aprueba el paso pendiente (normalmente RRHH final) con sustento Drive.
    Si no hay tablas WF, cae al UPDATE directo legacy.
    """
    sid = int(solicitud_id)
    drive_id = str(drive_file_id or '').strip()
    if not drive_id:
        return False
    cia = str(company or '').strip()
    per = str(person or '').strip()
    user = str(approval_user or '').strip()[:20]
    actor = str(person_actor or per or '').strip()

    # Camino con flujo multinivel
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        has_wf = _wf_tablas_listas(cursor)
        cursor.close()
        conn.close()
    except Exception:
        has_wf = False

    if has_wf and per:
        ok, _msg, _info = aprobar_paso_flujo_vacaciones(
            company=cia,
            person=per,
            line=sid,
            approval_user=user,
            person_actor=actor,
            profilecode=profilecode,
            menus=menus,
            unrestricted=unrestricted,
            web_admin=web_admin,
            drive_file_id=drive_id,
        )
        return ok

    conn = None
    try:
        comments = f'SUSTENTO_DRIVE:{drive_id}'
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        pk = _solicitud_vacaciones_pk_column(cursor)
        if pk == 'Line':
            if not per:
                return False
            cursor.execute(
                """
                UPDATE PR_SolicitudVacaciones
                SET status = 'A',
                    ApprovalUser = ?,
                    ApprovalDate = GETDATE(),
                    Comments = ?,
                    xlastuser = ?,
                    xlastdate = CONVERT(varchar(19), GETDATE(), 120)
                WHERE Line = ?
                  AND Company = ?
                  AND Person = ?
                  AND status = 'P'
                """,
                (user, comments[:255], user, sid, cia, per),
            )
        else:
            cursor.execute(
                """
                UPDATE PR_SolicitudVacaciones
                SET status = 'A',
                    ApprovalUser = ?,
                    ApprovalDate = GETDATE(),
                    Comments = ?,
                    xlastuser = ?,
                    xlastdate = CONVERT(varchar(19), GETDATE(), 120)
                WHERE Id = ?
                  AND Company = ?
                  AND status = 'P'
                """,
                (user, comments[:255], user, sid, cia),
            )
        ok = cursor.rowcount > 0
        conn.commit()
        cursor.close()
        conn.close()
        return ok
    except Exception as e:
        print(f'Error en aprobar_solicitud_vacaciones_con_sustento: {e}')
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


# --- Flujo multinivel vacaciones (AC_CostCenter.boss + ParentLevel*) ---

def _wf_tablas_listas(cursor):
    cursor.execute("SELECT OBJECT_ID('dbo.WF_SolicitudPaso', 'U'), OBJECT_ID('dbo.WF_FlujoConfig', 'U')")
    row = cursor.fetchone() or (None, None)
    return bool(row[0]) and bool(row[1])


def _wf_leer_config(cursor, company, tipo='VACACIONES'):
    cia = str(company or '').strip()
    tipo_s = str(tipo or 'VACACIONES').strip()
    default = [
        {'Orden': 1, 'TipoAprobador': 'JEFE_CC_CADENA', 'ProfileCode': None,
         'Descripcion': 'Jefe(s) por Centro de Costo / Organigrama'},
        {'Orden': 2, 'TipoAprobador': 'ROL_PERFIL', 'ProfileCode': 'APROBADOR',
         'Descripcion': 'Gestión de RR.HH. / Personal'},
    ]
    cursor.execute(
        """
        SELECT Orden, TipoAprobador, ProfileCode, Descripcion
        FROM dbo.WF_FlujoConfig
        WHERE Activo = 1
          AND TipoSolicitud = ?
          AND Company = CASE
                WHEN EXISTS (
                    SELECT 1 FROM dbo.WF_FlujoConfig x
                    WHERE x.Activo = 1 AND x.TipoSolicitud = ? AND x.Company = ?
                ) THEN ?
                ELSE ''
            END
        ORDER BY Orden
        """,
        (tipo_s, tipo_s, cia, cia),
    )
    out = []
    for r in cursor.fetchall():
        out.append({
            'Orden': int(r[0]),
            'TipoAprobador': str(r[1] or '').strip().upper(),
            'ProfileCode': (str(r[2]).strip() if r[2] else None) or None,
            'Descripcion': str(r[3] or '').strip() or None,
        })
    return out or default


def _wf_obtener_cc_row(cursor, company, cost_center):
    cia = str(company or '').strip()
    cc = str(cost_center or '').strip()
    if not cia or not cc:
        return None
    cursor.execute(
        """
        SELECT TOP 1
            CostCenter, CCCode, Name, Description, CCLevel,
            NULLIF(LTRIM(RTRIM(boss)), ''),
            NULLIF(LTRIM(RTRIM(ParentLevel1)), ''),
            NULLIF(LTRIM(RTRIM(ParentLevel2)), ''),
            NULLIF(LTRIM(RTRIM(parentlevel3)), '')
        FROM dbo.AC_CostCenter
        WHERE Company = ? AND CostCenter = ?
        """,
        (cia, cc),
    )
    row = cursor.fetchone()
    if not row:
        return None
    return {
        'CostCenter': str(row[0] or '').strip(),
        'CCCode': str(row[1] or '').strip(),
        'Name': str(row[2] or '').strip(),
        'Description': str(row[3] or '').strip(),
        'CCLevel': row[4],
        'boss': str(row[5] or '').strip() if row[5] else '',
        'ParentLevel1': str(row[6] or '').strip() if row[6] else '',
        'ParentLevel2': str(row[7] or '').strip() if row[7] else '',
        'ParentLevel3': str(row[8] or '').strip() if row[8] else '',
    }


def _wf_cadena_centros_costo(cursor, company, cost_center_inicial):
    """Recorre el CC del colaborador y sus padres (ParentLevel1→2→3)."""
    cadena = []
    visitados = set()
    actual = str(cost_center_inicial or '').strip()
    while actual and actual not in visitados:
        visitados.add(actual)
        row = _wf_obtener_cc_row(cursor, company, actual)
        if not row:
            break
        cadena.append(row)
        # Softland guarda el padre como CostCenter id en ParentLevel*
        siguiente = row.get('ParentLevel1') or row.get('ParentLevel2') or row.get('ParentLevel3') or ''
        # Si ParentLevel1 apunta al mismo nivel descriptivo, preferir el primer padre no vacío distinto
        for key in ('ParentLevel1', 'ParentLevel2', 'ParentLevel3'):
            cand = str(row.get(key) or '').strip()
            if cand and cand != actual and cand not in visitados:
                siguiente = cand
                break
        else:
            siguiente = ''
        actual = siguiente
    return cadena


def _wf_tiene_tipo_solicitud(cursor):
    cursor.execute("SELECT COL_LENGTH('dbo.WF_SolicitudPaso', 'TipoSolicitud')")
    row = cursor.fetchone()
    return bool(row and row[0])


def _wf_resolver_pasos_materializados(cursor, company, person, tipo_solicitud='VACACIONES'):
    """
    Arma la lista de pasos a insertar:
    - JEFE_CC_CADENA → un paso por cada CC con boss (deduplicado)
    - fallback BossPerson del empleado si la cadena no aportó jefes
    - ROL_PERFIL → paso final RRHH
    """
    cia = str(company or '').strip()
    per = str(person or '').strip()
    tipo_s = str(tipo_solicitud or 'VACACIONES').strip().upper() or 'VACACIONES'
    cursor.execute(
        """
        SELECT TOP 1
            NULLIF(LTRIM(RTRIM(CostCenter)), ''),
            NULLIF(LTRIM(RTRIM(BossPerson)), '')
        FROM dbo.PR_Employee
        WHERE Company = ? AND Person = ?
        """,
        (cia, per),
    )
    emp = cursor.fetchone()
    cost_center = str(emp[0] or '').strip() if emp and emp[0] else ''
    boss_person_fallback = str(emp[1] or '').strip() if emp and emp[1] else ''

    # Si el empleado no está en la misma Company de la solicitud, buscar por Person.
    if not cost_center:
        cursor.execute(
            """
            SELECT TOP 1
                NULLIF(LTRIM(RTRIM(CostCenter)), ''),
                NULLIF(LTRIM(RTRIM(BossPerson)), ''),
                Company
            FROM dbo.PR_Employee
            WHERE Person = ?
            ORDER BY CASE WHEN Company = ? THEN 0 ELSE 1 END
            """,
            (per, cia),
        )
        emp2 = cursor.fetchone()
        if emp2:
            cost_center = str(emp2[0] or '').strip()
            boss_person_fallback = str(emp2[1] or '').strip() if emp2[1] else boss_person_fallback
            if cost_center and str(emp2[2] or '').strip() != cia:
                # Resolver boss usando el Company real del empleado
                cia_emp = str(emp2[2] or '').strip()
                config = _wf_leer_config(cursor, cia, tipo_s)
                # reasignar cia solo para cadena CC
                return _wf_armar_pasos_desde_config(
                    cursor, cia_emp, per, cost_center, boss_person_fallback, config
                )

    config = _wf_leer_config(cursor, cia, tipo_s)
    return _wf_armar_pasos_desde_config(
        cursor, cia, per, cost_center, boss_person_fallback, config
    )


def _wf_armar_pasos_desde_config(cursor, company, person, cost_center, boss_person_fallback, config):
    cia = str(company or '').strip()
    per = str(person or '').strip()
    pasos = []
    nivel = 0
    jefes_ya = set()
    for cfg in config:
        tipo = str(cfg.get('TipoAprobador') or '').upper()
        if tipo == 'JEFE_CC_CADENA':
            cadena = _wf_cadena_centros_costo(cursor, cia, cost_center) if cost_center else []
            for cc_row in cadena:
                boss = str(cc_row.get('boss') or '').strip()
                if not boss or boss == per or boss in jefes_ya:
                    continue
                jefes_ya.add(boss)
                nivel += 1
                code = cc_row.get('CCCode') or cc_row.get('Name') or cc_row.get('CostCenter')
                pasos.append({
                    'Nivel': nivel,
                    'TipoAprobador': 'JEFE_CC',
                    'CostCenter': cc_row.get('CostCenter'),
                    'CostCenterCode': code,
                    'AprobadorPerson': boss,
                    'ProfileCode': None,
                    'Descripcion': f'Jefe CC {code}' if code else 'Jefe inmediato (Centro de Costo)',
                })
            if not any(p['TipoAprobador'] == 'JEFE_CC' for p in pasos) and boss_person_fallback and boss_person_fallback != per:
                nivel += 1
                jefes_ya.add(boss_person_fallback)
                pasos.append({
                    'Nivel': nivel,
                    'TipoAprobador': 'JEFE_CC',
                    'CostCenter': cost_center or None,
                    'CostCenterCode': None,
                    'AprobadorPerson': boss_person_fallback,
                    'ProfileCode': None,
                    'Descripcion': 'Jefe inmediato (BossPerson)',
                })
        elif tipo == 'ROL_PERFIL':
            nivel += 1
            perfil = str(cfg.get('ProfileCode') or 'APROBADOR').strip() or 'APROBADOR'
            desc = cfg.get('Descripcion') or f'Perfil {perfil}'
            pasos.append({
                'Nivel': nivel,
                'TipoAprobador': 'ROL_PERFIL',
                'CostCenter': None,
                'CostCenterCode': None,
                'AprobadorPerson': None,
                'ProfileCode': perfil,
                'Descripcion': desc,
            })
    if not pasos:
        pasos.append({
            'Nivel': 1,
            'TipoAprobador': 'ROL_PERFIL',
            'CostCenter': None,
            'CostCenterCode': None,
            'AprobadorPerson': None,
            'ProfileCode': 'APROBADOR',
            'Descripcion': 'Gestión de RR.HH. / Personal',
        })
    return pasos


def crear_pasos_flujo_solicitud(company, person, line, tipo_solicitud='VACACIONES', cursor=None):
    """Inserta WF_SolicitudPaso tipado. Idempotente."""
    own_conn = cursor is None
    conn = None
    try:
        if own_conn:
            conn = DatabaseConfig.get_connection()
            cursor = conn.cursor()
        if not _wf_tablas_listas(cursor):
            return False
        cia = str(company or '').strip()
        per = str(person or '').strip()
        line_i = int(line)
        tipo_s = str(tipo_solicitud or 'VACACIONES').strip().upper() or 'VACACIONES'
        has_tipo = _wf_tiene_tipo_solicitud(cursor)
        if has_tipo:
            cursor.execute(
                """
                SELECT COUNT(*) FROM dbo.WF_SolicitudPaso
                WHERE Company = ? AND Person = ? AND Line = ? AND TipoSolicitud = ?
                """,
                (cia, per, line_i, tipo_s),
            )
        else:
            cursor.execute(
                """
                SELECT COUNT(*) FROM dbo.WF_SolicitudPaso
                WHERE Company = ? AND Person = ? AND Line = ?
                """,
                (cia, per, line_i),
            )
        if int((cursor.fetchone() or [0])[0] or 0) > 0:
            return True
        pasos = _wf_resolver_pasos_materializados(cursor, cia, per, tipo_s)
        for p in pasos:
            if has_tipo:
                cursor.execute(
                    """
                    INSERT INTO dbo.WF_SolicitudPaso (
                        Company, Person, Line, Nivel, TipoAprobador,
                        CostCenter, CostCenterCode, AprobadorPerson, ProfileCode,
                        Descripcion, Estado, TipoSolicitud
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'P', ?)
                    """,
                    (
                        cia, per, line_i, int(p['Nivel']), p['TipoAprobador'],
                        p.get('CostCenter'), p.get('CostCenterCode'),
                        p.get('AprobadorPerson'), p.get('ProfileCode'),
                        (p.get('Descripcion') or '')[:120], tipo_s,
                    ),
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO dbo.WF_SolicitudPaso (
                        Company, Person, Line, Nivel, TipoAprobador,
                        CostCenter, CostCenterCode, AprobadorPerson, ProfileCode,
                        Descripcion, Estado
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'P')
                    """,
                    (
                        cia, per, line_i, int(p['Nivel']), p['TipoAprobador'],
                        p.get('CostCenter'), p.get('CostCenterCode'),
                        p.get('AprobadorPerson'), p.get('ProfileCode'),
                        (p.get('Descripcion') or '')[:120],
                    ),
                )
        if own_conn:
            conn.commit()
        return True
    except Exception as e:
        print(f'Error en crear_pasos_flujo_solicitud: {e}')
        if own_conn and conn:
            try:
                conn.rollback()
            except Exception:
                pass
        return False
    finally:
        if own_conn and conn:
            try:
                conn.close()
            except Exception:
                pass


def crear_pasos_flujo_solicitud_vacaciones(company, person, line, cursor=None):
    return crear_pasos_flujo_solicitud(company, person, line, 'VACACIONES', cursor=cursor)


def asegurar_pasos_flujo_solicitud(company, person, line, tipo_solicitud='VACACIONES'):
    return crear_pasos_flujo_solicitud(company, person, line, tipo_solicitud)


def asegurar_pasos_flujo_solicitud_vacaciones(company, person, line):
    return asegurar_pasos_flujo_solicitud(company, person, line, 'VACACIONES')


def get_pasos_flujo_solicitud(company, person, line, tipo_solicitud='VACACIONES'):
    conn = None
    try:
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        if not _wf_tablas_listas(cursor):
            return []
        tipo_s = str(tipo_solicitud or 'VACACIONES').strip().upper() or 'VACACIONES'
        if _wf_tiene_tipo_solicitud(cursor):
            cursor.execute(
                """
                SELECT Nivel, TipoAprobador, CostCenter, CostCenterCode,
                       AprobadorPerson, ProfileCode, Descripcion, Estado,
                       UserID, FechaRespuesta, Observacion
                FROM dbo.WF_SolicitudPaso
                WHERE Company = ? AND Person = ? AND Line = ? AND TipoSolicitud = ?
                ORDER BY Nivel
                """,
                (str(company or '').strip(), str(person or '').strip(), int(line), tipo_s),
            )
        else:
            cursor.execute(
                """
                SELECT Nivel, TipoAprobador, CostCenter, CostCenterCode,
                       AprobadorPerson, ProfileCode, Descripcion, Estado,
                       UserID, FechaRespuesta, Observacion
                FROM dbo.WF_SolicitudPaso
                WHERE Company = ? AND Person = ? AND Line = ?
                ORDER BY Nivel
                """,
                (str(company or '').strip(), str(person or '').strip(), int(line)),
            )
        cols = [c[0] for c in cursor.description]
        rows = [dict(zip(cols, r)) for r in cursor.fetchall()]
        cursor.close()
        conn.close()
        return rows
    except Exception as e:
        print(f'Error en get_pasos_flujo_solicitud: {e}')
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_pasos_flujo_solicitud_vacaciones(company, person, line):
    return get_pasos_flujo_solicitud(company, person, line, 'VACACIONES')


def resumir_estado_flujo_vacaciones(pasos, status_solicitud=None):
    """Chip / texto para historial y bandeja."""
    status_sol = str(status_solicitud or '').strip().upper()
    pasos = list(pasos or [])
    if not pasos:
        if status_sol == 'A':
            return {
                'codigo': 'APROBADO', 'label': 'Aprobado', 'chip': 'success',
                'nivel_actual': None, 'total_niveles': 0, 'detalle': 'Aprobado',
            }
        if status_sol == 'R':
            return {
                'codigo': 'RECHAZADO', 'label': 'Rechazado', 'chip': 'danger',
                'nivel_actual': None, 'total_niveles': 0, 'detalle': 'Rechazado',
            }
        return {
            'codigo': 'PENDIENTE', 'label': 'Pendiente', 'chip': 'warning',
            'nivel_actual': None, 'total_niveles': 0, 'detalle': 'Pendiente',
        }

    total = len(pasos)
    if any(str(p.get('Estado') or '').upper() == 'R' for p in pasos) or status_sol == 'R':
        rechazo = next((p for p in pasos if str(p.get('Estado') or '').upper() == 'R'), None)
        det = (rechazo or {}).get('Descripcion') or 'Rechazado'
        obs = str((rechazo or {}).get('Observacion') or '').strip()
        return {
            'codigo': 'RECHAZADO', 'label': 'Rechazado', 'chip': 'danger',
            'nivel_actual': (rechazo or {}).get('Nivel'), 'total_niveles': total,
            'detalle': f'Rechazado — {det}' + (f': {obs}' if obs else ''),
        }
    pend = next((p for p in pasos if str(p.get('Estado') or '').upper() == 'P'), None)
    if pend is None or status_sol == 'A':
        return {
            'codigo': 'APROBADO', 'label': 'Aprobado', 'chip': 'success',
            'nivel_actual': total, 'total_niveles': total,
            'detalle': f'Aprobado ({total}/{total})',
        }
    nivel = int(pend.get('Nivel') or 0)
    desc = str(pend.get('Descripcion') or '').strip() or f'Nivel {nivel}'
    chip = 'warning' if nivel <= 1 else 'info'
    return {
        'codigo': 'EN_APROBACION',
        'label': f'En aprobación ({nivel}/{total})',
        'chip': chip,
        'nivel_actual': nivel,
        'total_niveles': total,
        'detalle': f'Nivel {nivel}/{total}: {desc}',
    }


def usuario_puede_actuar_paso_vacaciones(paso, person_actor, profilecode, menus=None, unrestricted=False, web_admin=False,
                                         pasos_solicitud=None, approval_userid=None):
    """
    True si el usuario actual puede aprobar/rechazar el paso pendiente.
    - JEFE_CC: solo el Person del boss del centro de costo.
    - ROL_PERFIL: solo si el perfil web coincide (p.ej. APROBADOR). Sin bypass admin/unrestricted.
    - Segregación: quien ya firmó un nivel de la misma solicitud no puede firmar otro.
    """
    if not paso or str(paso.get('Estado') or '').upper() != 'P':
        return False
    tipo = str(paso.get('TipoAprobador') or '').upper()
    per = str(person_actor or '').strip()
    uid = str(approval_userid or '').strip().upper()

    # Un mismo usuario no aprueba dos niveles de la misma solicitud.
    for prev in pasos_solicitud or []:
        if str(prev.get('Estado') or '').upper() != 'A':
            continue
        prev_uid = str(prev.get('UserID') or '').strip().upper()
        if uid and prev_uid and uid == prev_uid:
            return False
        # Si firmó como jefe (Person), tampoco cierra RRHH con otro perfil.
        if (
            tipo == 'ROL_PERFIL'
            and per
            and str(prev.get('TipoAprobador') or '').upper() == 'JEFE_CC'
            and per == str(prev.get('AprobadorPerson') or '').strip()
        ):
            return False

    if tipo == 'JEFE_CC':
        return bool(per) and per == str(paso.get('AprobadorPerson') or '').strip()
    if tipo == 'ROL_PERFIL':
        # Firma RRHH = perfil exacto (APROBADOR). El menú solo abre la bandeja.
        perfil_req = str(paso.get('ProfileCode') or 'APROBADOR').strip().upper()
        perfil_user = str(profilecode or '').strip().upper()
        return bool(perfil_user) and perfil_user == perfil_req
    return False


def resolver_accion_flujo(company, person_solicitud, line, person_actor, profilecode,
                          menus=None, unrestricted=False, web_admin=False,
                          approval_userid=None, tipo_solicitud='VACACIONES'):
    """Devuelve dict con paso pendiente y flags can_approve / can_reject."""
    tipo_s = str(tipo_solicitud or 'VACACIONES').strip().upper() or 'VACACIONES'
    asegurar_pasos_flujo_solicitud(company, person_solicitud, line, tipo_s)
    pasos = get_pasos_flujo_solicitud(company, person_solicitud, line, tipo_s)
    resumen = resumir_estado_flujo_vacaciones(pasos)
    pend = next((p for p in pasos if str(p.get('Estado') or '').upper() == 'P'), None)
    can = usuario_puede_actuar_paso_vacaciones(
        pend, person_actor, profilecode, menus=menus,
        unrestricted=unrestricted, web_admin=web_admin,
        pasos_solicitud=pasos, approval_userid=approval_userid,
    ) if pend else False
    es_final = bool(pend) and int(pend.get('Nivel') or 0) == len(pasos)
    es_rrhh = bool(pend) and str(pend.get('TipoAprobador') or '').upper() == 'ROL_PERFIL'
    return {
        'pasos': pasos,
        'resumen': resumen,
        'paso_pendiente': pend,
        'can_approve': can,
        'can_reject': can,
        'requires_sustento': False,
        'can_upload_sustento': bool(can and es_final and es_rrhh and tipo_s == 'VACACIONES'),
        'es_nivel_final': es_final,
        'tipo_solicitud': tipo_s,
    }


def resolver_accion_flujo_vacaciones(company, person_solicitud, line, person_actor, profilecode,
                                     menus=None, unrestricted=False, web_admin=False,
                                     approval_userid=None):
    return resolver_accion_flujo(
        company, person_solicitud, line, person_actor, profilecode,
        menus=menus, unrestricted=unrestricted, web_admin=web_admin,
        approval_userid=approval_userid, tipo_solicitud='VACACIONES',
    )


def _wf_marcar_paso(cursor, company, person, line, nivel, estado, user_id, observacion=None,
                    tipo_solicitud='VACACIONES'):
    """Marca el paso. No confiar en cursor.rowcount (pyodbc/SQL Server + triggers)."""
    cia = str(company or '').strip()
    per = str(person or '').strip()
    line_i = int(line)
    nivel_i = int(nivel)
    est = str(estado).upper()[:1]
    tipo_s = str(tipo_solicitud or 'VACACIONES').strip().upper() or 'VACACIONES'
    has_tipo = _wf_tiene_tipo_solicitud(cursor)
    if has_tipo:
        cursor.execute(
            """
            UPDATE dbo.WF_SolicitudPaso
            SET Estado = ?,
                UserID = ?,
                FechaRespuesta = GETDATE(),
                Observacion = ?
            WHERE Company = ? AND Person = ? AND Line = ? AND Nivel = ?
              AND TipoSolicitud = ? AND Estado = 'P'
            """,
            (
                est, str(user_id or '').strip()[:20], (observacion or '')[:500] or None,
                cia, per, line_i, nivel_i, tipo_s,
            ),
        )
        cursor.execute(
            """
            SELECT Estado FROM dbo.WF_SolicitudPaso
            WHERE Company = ? AND Person = ? AND Line = ? AND Nivel = ? AND TipoSolicitud = ?
            """,
            (cia, per, line_i, nivel_i, tipo_s),
        )
    else:
        cursor.execute(
            """
            UPDATE dbo.WF_SolicitudPaso
            SET Estado = ?,
                UserID = ?,
                FechaRespuesta = GETDATE(),
                Observacion = ?
            WHERE Company = ? AND Person = ? AND Line = ? AND Nivel = ? AND Estado = 'P'
            """,
            (
                est, str(user_id or '').strip()[:20], (observacion or '')[:500] or None,
                cia, per, line_i, nivel_i,
            ),
        )
        cursor.execute(
            """
            SELECT Estado FROM dbo.WF_SolicitudPaso
            WHERE Company = ? AND Person = ? AND Line = ? AND Nivel = ?
            """,
            (cia, per, line_i, nivel_i),
        )
    row = cursor.fetchone()
    return bool(row) and str(row[0] or '').strip().upper() == est


def _wf_cerrar_solicitud_aprobada(cursor, pk, company, person, line, user, comments=None):
    """Pasa la solicitud a status A. Verifica con SELECT (rowcount no es fiable)."""
    cia = str(company or '').strip()
    per = str(person or '').strip()
    line_i = int(line)
    user_s = str(user or '').strip()[:20]
    if pk == 'Line':
        if comments:
            cursor.execute(
                """
                UPDATE PR_SolicitudVacaciones
                SET status = 'A',
                    ApprovalUser = ?,
                    ApprovalDate = GETDATE(),
                    Comments = ?,
                    xlastuser = ?,
                    xlastdate = CONVERT(varchar(19), GETDATE(), 120)
                WHERE Line = ? AND Company = ? AND Person = ? AND status = 'P'
                """,
                (user_s, comments, user_s, line_i, cia, per),
            )
        else:
            cursor.execute(
                """
                UPDATE PR_SolicitudVacaciones
                SET status = 'A',
                    ApprovalUser = ?,
                    ApprovalDate = GETDATE(),
                    xlastuser = ?,
                    xlastdate = CONVERT(varchar(19), GETDATE(), 120)
                WHERE Line = ? AND Company = ? AND Person = ? AND status = 'P'
                """,
                (user_s, user_s, line_i, cia, per),
            )
        cursor.execute(
            """
            SELECT status FROM PR_SolicitudVacaciones
            WHERE Line = ? AND Company = ? AND Person = ?
            """,
            (line_i, cia, per),
        )
    else:
        if comments:
            cursor.execute(
                """
                UPDATE PR_SolicitudVacaciones
                SET status = 'A',
                    ApprovalUser = ?,
                    ApprovalDate = GETDATE(),
                    Comments = ?,
                    xlastuser = ?,
                    xlastdate = CONVERT(varchar(19), GETDATE(), 120)
                WHERE Id = ? AND Company = ? AND status = 'P'
                """,
                (user_s, comments, user_s, line_i, cia),
            )
        else:
            cursor.execute(
                """
                UPDATE PR_SolicitudVacaciones
                SET status = 'A',
                    ApprovalUser = ?,
                    ApprovalDate = GETDATE(),
                    xlastuser = ?,
                    xlastdate = CONVERT(varchar(19), GETDATE(), 120)
                WHERE Id = ? AND Company = ? AND status = 'P'
                """,
                (user_s, user_s, line_i, cia),
            )
        cursor.execute(
            """
            SELECT status FROM PR_SolicitudVacaciones
            WHERE Id = ? AND Company = ?
            """,
            (line_i, cia),
        )
    row = cursor.fetchone()
    return bool(row) and str(row[0] or '').strip().upper() == 'A'


def aprobar_paso_flujo_vacaciones(company, person, line, approval_user, person_actor,
                                  profilecode=None, menus=None, unrestricted=False, web_admin=False,
                                  observacion=None, drive_file_id=None):
    """
    Aprueba el paso pendiente que le corresponde al actor.
    Si es el último nivel: status solicitud = A (+ sustento opcional en Comments).
    Si no: deja status = P.
    Retorna (ok: bool, mensaje: str, info: dict)
    """
    conn = None
    try:
        user = str(approval_user or '').strip()[:20]
        info = resolver_accion_flujo_vacaciones(
            company, person, line, person_actor, profilecode,
            menus=menus, unrestricted=unrestricted, web_admin=web_admin,
            approval_userid=user,
        )
        if not info.get('can_approve'):
            return False, 'No tiene pendiente de aprobación en esta solicitud.', info
        pend = info['paso_pendiente']
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        pk = _solicitud_vacaciones_pk_column(cursor)
        cia = str(company or '').strip()
        per = str(person or '').strip()
        line_i = int(line)

        if not _wf_marcar_paso(
            cursor, cia, per, line_i, pend['Nivel'], 'A', user, observacion,
            tipo_solicitud='VACACIONES',
        ):
            conn.rollback()
            return False, 'El paso ya fue resuelto por otro usuario.', info

        es_final = info.get('es_nivel_final')
        if es_final:
            comments = None
            drive_id = str(drive_file_id or '').strip()
            if drive_id:
                comments = f'SUSTENTO_DRIVE:{drive_id}'[:255]
            if not _wf_cerrar_solicitud_aprobada(cursor, pk, cia, per, line_i, user, comments):
                conn.rollback()
                return False, 'No se pudo cerrar la solicitud (ya no está pendiente).', info
            msg = 'Solicitud aprobada en todos los niveles.'
            resumen = {
                'codigo': 'APROBADO', 'label': 'Aprobado', 'chip': 'success',
                'nivel_actual': info.get('resumen', {}).get('total_niveles'),
                'total_niveles': info.get('resumen', {}).get('total_niveles'),
                'detalle': 'Aprobado',
            }
        else:
            if pk == 'Line':
                cursor.execute(
                    """
                    UPDATE PR_SolicitudVacaciones
                    SET xlastuser = ?,
                        xlastdate = CONVERT(varchar(19), GETDATE(), 120)
                    WHERE Line = ? AND Company = ? AND Person = ? AND status = 'P'
                    """,
                    (user, line_i, cia, per),
                )
            msg = (
                f"Nivel {pend.get('Nivel')} aprobado "
                f"({pend.get('Descripcion') or ''}). Pasa al siguiente nivel."
            )
            total = int((info.get('resumen') or {}).get('total_niveles') or 0)
            siguiente = int(pend.get('Nivel') or 0) + 1
            resumen = {
                'codigo': 'EN_APROBACION',
                'label': f'En aprobación ({siguiente}/{total})' if total else 'En aprobación',
                'chip': 'info',
                'nivel_actual': siguiente,
                'total_niveles': total,
                'detalle': f'Nivel {siguiente}/{total}' if total else 'Siguiente nivel',
            }

        conn.commit()
        try:
            cursor.close()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass
        conn = None
        info_out = dict(info)
        info_out['resumen'] = resumen
        info_out['can_approve'] = False
        info_out['can_reject'] = False
        info_out['paso_pendiente'] = None
        return True, msg, info_out
    except Exception as e:
        print(f'Error en aprobar_paso_flujo_vacaciones: {e}')
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        return False, str(e), {}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def rechazar_paso_flujo_vacaciones(company, person, line, approval_user, person_actor,
                                   profilecode=None, menus=None, unrestricted=False, web_admin=False,
                                   observacion=None):
    """Rechaza el paso actual y cierra la solicitud en R. Motivo obligatorio."""
    motivo = str(observacion or '').strip()
    if not motivo:
        return False, 'El motivo de rechazo es obligatorio.', {}
    conn = None
    try:
        user = str(approval_user or '').strip()[:20]
        info = resolver_accion_flujo_vacaciones(
            company, person, line, person_actor, profilecode,
            menus=menus, unrestricted=unrestricted, web_admin=web_admin,
            approval_userid=user,
        )
        if not info.get('can_reject'):
            return False, 'No tiene pendiente de rechazo en esta solicitud.', info
        pend = info['paso_pendiente']
        conn = DatabaseConfig.get_connection()
        cursor = conn.cursor()
        pk = _solicitud_vacaciones_pk_column(cursor)
        cia = str(company or '').strip()
        per = str(person or '').strip()
        line_i = int(line)

        if not _wf_marcar_paso(
            cursor, cia, per, line_i, pend['Nivel'], 'R', user, motivo,
            tipo_solicitud='VACACIONES',
        ):
            conn.rollback()
            return False, 'El paso ya fue resuelto por otro usuario.', info

        # Cancelar restantes pendientes
        if _wf_tiene_tipo_solicitud(cursor):
            cursor.execute(
                """
                UPDATE dbo.WF_SolicitudPaso
                SET Estado = 'R',
                    UserID = ?,
                    FechaRespuesta = GETDATE(),
                    Observacion = ?
                WHERE Company = ? AND Person = ? AND Line = ?
                  AND TipoSolicitud = 'VACACIONES' AND Estado = 'P'
                """,
                (user, f'Cerrado por rechazo en nivel {pend.get("Nivel")}'[:500], cia, per, line_i),
            )
        else:
            cursor.execute(
                """
                UPDATE dbo.WF_SolicitudPaso
                SET Estado = 'R',
                    UserID = ?,
                    FechaRespuesta = GETDATE(),
                    Observacion = ?
                WHERE Company = ? AND Person = ? AND Line = ? AND Estado = 'P'
                """,
                (user, f'Cerrado por rechazo en nivel {pend.get("Nivel")}'[:500], cia, per, line_i),
            )

        if pk == 'Line':
            cursor.execute(
                """
                UPDATE PR_SolicitudVacaciones
                SET status = 'R',
                    ApprovalUser = ?,
                    ApprovalDate = GETDATE(),
                    Comments = ?,
                    xlastuser = ?,
                    xlastdate = CONVERT(varchar(19), GETDATE(), 120)
                WHERE Line = ? AND Company = ? AND Person = ? AND status = 'P'
                """,
                (user, motivo[:255], user, line_i, cia, per),
            )
            cursor.execute(
                """
                SELECT status FROM PR_SolicitudVacaciones
                WHERE Line = ? AND Company = ? AND Person = ?
                """,
                (line_i, cia, per),
            )
        else:
            cursor.execute(
                """
                UPDATE PR_SolicitudVacaciones
                SET status = 'R',
                    ApprovalUser = ?,
                    ApprovalDate = GETDATE(),
                    Comments = ?,
                    xlastuser = ?,
                    xlastdate = CONVERT(varchar(19), GETDATE(), 120)
                WHERE Id = ? AND Company = ? AND status = 'P'
                """,
                (user, motivo[:255], user, line_i, cia),
            )
            cursor.execute(
                """
                SELECT status FROM PR_SolicitudVacaciones
                WHERE Id = ? AND Company = ?
                """,
                (line_i, cia),
            )
        row_st = cursor.fetchone()
        if not row_st or str(row_st[0] or '').strip().upper() != 'R':
            conn.rollback()
            return False, 'No se pudo rechazar la solicitud (ya no está pendiente).', info
        conn.commit()
        try:
            cursor.close()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass
        conn = None
        return True, 'Solicitud rechazada.', info
    except Exception as e:
        print(f'Error en rechazar_paso_flujo_vacaciones: {e}')
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        return False, str(e), {}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


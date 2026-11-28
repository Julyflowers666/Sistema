import os
from flask import Flask, render_template
from flask import (request, render_template, redirect, flash, url_for, session)
from datetime import date, datetime
from mysql.connector import Error
import mysql.connector
from mysql.connector import IntegrityError
from werkzeug.security import (check_password_hash, generate_password_hash)
from dotenv import load_dotenv
from functools import wraps
from datetime import timedelta

    
load_dotenv()
app = Flask(__name__)

app.secret_key = os.environ["FLASK_SECRET_KEY"]
if not app.secret_key:
    raise RuntimeError("Configure a CHAVE SECRETA no arquivo .env")

SUPERUSUARIO = 4
ADMINISTRATIVO = 1
DOCENTE = 2

def login_obrigatorio(funcao):
    @wraps(funcao)
    def verificar (*args, **kwargs):
        if "id_usuario" not in session:
            flash("faça login para continuar","warning")
            return redirect(url_for("login"))

        return funcao(*args,**kwargs)

    return verificar

def perfil_obrigatorio(*perfis_permitidos):
    def decorador(funcao):
        @wraps(funcao)
        def verificar_perfil(*args, **kwargs):
            #Verificar se o usuario está autenticado
            if "id_usuario" not in session:
                flash("Realize o login para continuar.", "warning")
                return redirect(url_for("login"))
            #Recupera o perfil do usuário
            perfil_usuario = session.get("id_perfil")
            #Verifica se o perfil possui permissão
            if perfil_usuario not in perfis_permitidos:
                flash("Você não possui permissão para acessar esta página.", "danger")
                return redirect(url_for("dashboard"))
            return funcao(*args, **kwargs)
        return verificar_perfil
    return decorador

def conectar_banco():
#ABRE A CONEXÃO COM MYSQL USANDO O ARQUIVO .ENV
    return mysql.connector.connect(
        host=os.getenv("DB_HOST"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        database=os.getenv("DB_NAME")
    )

@app.route("/")
def inicio():
    return "<h1>Bem-Vindo ao Senac Reserva</h1>"

@app.route("/administracao")
@perfil_obrigatorio(SUPERUSUARIO, ADMINISTRATIVO)
def administracao():
    return render_template("administracao.html")


@app.route("/salas")
@login_obrigatorio
def listar_salas():
    conexao = None
    curso = None
    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)
        cursor.execute("""
                SELECT id_sala, tipo_sala, capacidade, nome_sala,
                descricao, disponibilidade
                FROM sala
                ORDER BY id_sala
                """)
        salas = cursor.fetchall()
        return render_template("salas.html", salas=salas)
    except Error:
        app.logger.exception("falha ao consultar salas")
        return render_template("error.html", mensagem="nao foi possivel consultar as salas"), 500
    finally:
        if curso: cursor.close()
        if conexao and conexao.is_connected(): conexao.close()


@app.route("/reservas", methods=["GET", "POST"])
@login_obrigatorio
def reservar():

    id_usuario = session["id_usuario"]

    if request.method == "GET":
        conexao = None
        cursor = None
        try:
            conexao = conectar_banco()
            cursor = conexao.cursor (dictionary=True)
            cursor.execute('SELECT id_sala, nome_sala FROM sala WHERE disponibilidade = 1 ORDER BY id_sala')
            salas = cursor.fetchall()
            return render_template("reservas.html", salas=salas)
        except Error:
            app.logger.exception("falha ao carregar salas")
            return render_template("erro.html", mensagem="nao foi possivel carregar o formulario")
        finally:
            if cursor: cursor.close()
            if conexao and conexao.is_connected(): conexao.close()

    #le e valida os dados enviados
    try:
        id_sala = int(request.form["id_sala"])
        data_reserva = date.fromisoformat(
            request.form["data_reserva"]
        )
        horario_inicio = datetime.strptime(
            request.form["horario_inicio"], "%H:%M"
        ).time()
        horario_fim = datetime.strptime(
            request.form["horario_fim"], "%H:%M"
        ).time()
        finalidade = request.form["finalidade"].strip()

    except (KeyError, ValueError):
        flash("Dados Inválidos.", "danger")
        return redirect("/reservas")

    if horario_inicio >= horario_fim:
        flash("Horário final deve ser maior q o inicial", "danger")
        return redirect ("/reservas")

    if data_reserva < date.today():
        flash("A data não pode estar no passado.", "danger")
        return redirect("/reservas")

    if not finalidade or len(finalidade) > 200:
        flash("a finalidade deve ter entre 1 e 200 carancter", "danger")
        return redirect("/reservas")

    conexao = None
    cursor = None
    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)
        conexao.start_transaction()
        #Verifica se a sala existe e está na ativa
        cursor.execute("""
            SELECT id_sala FROM sala
            WHERE id_sala = %s AND disponibilidade = 1
            FOR UPDATE
            """,(id_sala,))
        if cursor.fetchone() is None:
            conexao.rollback()
            flash("Sala inexistente ou inativa.", "danger")
            return redirect("/reservas")

        #confere se o usuario temporario existe
        cursor.execute(
            """
            SELECT id_usuario
            FROM usuario
            WHERE id_usuario = %s AND ativo = 1
            """,
            (id_usuario,)
        )
        if cursor.fetchone() is None:
            conexao.rollback()
            flash("Usuario de teste nao cadastrado")
            return redirect("/reservas")
        #Verifica conflito de horário
        cursor.execute("""
            SELECT COUNT(*) AS total
            FROM reserva
            WHERE id_sala = %s
                AND data_reserva = %s
                AND status = 'confirmada'
                AND horario_inicio < %s
                AND horario_fim > %s
            """, (
                id_sala, data_reserva, horario_fim, horario_inicio))

        if cursor.fetchone()["total"] > 0:
            conexao.rollback()
            flash("Sala já reservada nesse horário.","danger")
            return redirect("/reservas")
        
# Gravar a reserva
        cursor.execute("""
            INSERT INTO reserva
            (
            horario_inicio, horario_fim, id_sala, id_usuario, data_reserva, status, finalidade)
            VALUES
            (%s, %s , %s , %s , %s , %s , %s)""",(
            horario_inicio, horario_fim, id_sala, id_usuario, data_reserva, "Confirmada", finalidade
            ))
        conexao.commit()


        flash("Reserva realizada com sucesso!", "success")
        return redirect("/reservas")

    except Error:
        if conexao.in_transaction:
            conexao.rollback()
        app.logger.exception("Erro ao salvar a reserva")
        flash("Erro ao cadastrar a reserva", "danger")
        return redirect("/reservas")

    finally:
        if cursor is not None:
            cursor.close()

        if conexao is not None and conexao.is_connected():
            conexao.close()

@app.route("/login", methods = ["GET", "POST"])
def login():

    if request.method == "GET":
        return render_template("login.html")

    email = request.form.get("email", "").strip()
    senha = request.form.get("senha","")

    conexao = None
    cursor = None

    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)

        cursor.execute("""
            SELECT id_usuario, id_perfil, nome, email, senha
            From usuario
            WHERE email = %s
            AND ativo =  1""",(email,))

        usuario = cursor.fetchone()

        if not usuario or not check_password_hash(
            usuario ["senha"], senha
        ):
            flash("E-mail ou senha invalido", "danger")
            return redirect(url_for("login"))

        session.clear()

        session["id_usuario"] = usuario["id_usuario"]
        session["nome"] = usuario["nome"]
        session["id_perfil"] = usuario["id_perfil"]

        flash("login realizado com sucesso","sucess")
        return redirect(url_for("minhas_reservas"))
    except:
        app.logger.exception("error durante o login")
        flash("nao foi possivel realizar o login", "danger")
        return redirect(url_for("login"))

    finally:
        if cursor is not None:
            cursor.close()
        if conexao is not None:
            conexao.close()
####################

@app.route("/logout", methods=["POST"])
@login_obrigatorio
def logout():
    session.clear()
    flash("Você saiu do sistema.", "info")
    return redirect(url_for("login"))

@app.route("/minhas_reservas", methods=["GET"])
@login_obrigatorio
def minhas_reservas():
    id_usuario = session["id_usuario"]
    conexao = None
    cursor = None

    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)

        cursor.execute("""
                SELECT r.id_reserva, s.nome_sala AS nome_sala,
                r.data_reserva, r.horario_inicio, r.horario_fim,
                r.finalidade, r.status 
                FROM reserva AS r
                INNER JOIN sala AS s ON r.id_sala = s.id_sala
                WHERE r.id_usuario = %s
                ORDER BY 
                r.data_reserva DESC,
                r.horario_inicio DESC""", (id_usuario,))

        reservas = cursor.fetchall()
        return render_template("minhas_reservas.html", reservas=reservas)
    
   # except Exception:
        app.logger.exception("Erro ao consultar reservas")
        flash("Não foi possível consultar suas reservas.", "danger")
        return redirect(url_for("listar_salas"))#
    
    except Exception as erro:
        app.logger.exception("Erro ao consultar reservas")
        return f"<h1>O erro é:</h1><p>{erro}</p>"
    
    finally:
        if cursor is not None:
            cursor.close()
        if conexao is not None:
            conexao.close()

@app.route("/dashboard")
@login_obrigatorio
def dashboard():
    return render_template("dashboard.html")

@app.route("/reservas/<int:id_reserva>/editar", methods=["GET", "POST"])
@login_obrigatorio
def editar_reserva(id_reserva):
    id_usuario = session["id_usuario"]
    conexao = None
    cursor = None

    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)

        # Busca a reserva do usuário
        cursor.execute("""
            SELECT *
            FROM reserva
            WHERE id_reserva = %s
            AND id_usuario = %s
            AND status = 'Confirmada'
        """, (id_reserva, id_usuario))

        reserva = cursor.fetchone()

        if reserva is None:
            flash("Reserva não encontrada ou sem permissão", "danger")
            return redirect(url_for("minhas_reservas"))

        # Carrega as salas disponíveis
        cursor.execute("""
            SELECT id_sala, nome_sala
            FROM sala
            WHERE disponibilidade = 1
            ORDER BY nome_sala
        """)
        salas = cursor.fetchall()

        # Quando abrir a página
        if request.method == "GET":
            reserva["horario_inicio"] = formatar_hora(reserva["horario_inicio"])
            reserva["horario_fim"] = formatar_hora(reserva["horario_fim"])

            return render_template(
                "editar_reserva.html",
                reserva=reserva,
                salas=salas
            )

        # Quando enviar o formulário
        id_sala = request.form.get("id_sala", type=int)
        data_reserva = request.form.get("data_reserva", "")
        horario_inicio = request.form.get("horario_inicio")
        horario_fim = request.form.get("horario_fim")
        finalidade = request.form.get("finalidade", "").strip()

        cursor.execute("""
            UPDATE reserva
            SET
                id_sala = %s,
                data_reserva = %s,
                horario_inicio = %s,
                horario_fim = %s,
                finalidade = %s
            WHERE id_reserva = %s
            AND id_usuario = %s
        """, (
            id_sala,
            data_reserva,
            horario_inicio,
            horario_fim,
            finalidade,
            id_reserva,
            id_usuario
        ))

        conexao.commit()

        flash("Reserva atualizada com sucesso!", "success")
        return redirect(url_for("minhas_reservas"))

    except Exception:
        if conexao is not None:
            conexao.rollback()

        app.logger.exception("Erro ao editar reserva")
        flash("Não foi possível atualizar a reserva.", "danger")
        return redirect(url_for("minhas_reservas"))

    finally:
        if cursor is not None:
            cursor.close()

        if conexao is not None:
            conexao.close()

def formatar_hora(valor):
    if isinstance(valor, timedelta):
        total_segundos = int(valor.total_seconds())
        horas = total_segundos // 3600
        minutos = (total_segundos % 3600) // 60

        return f"{horas:02d}: {minutos:02d}"
    return str (valor) [:5]

@app.route("/reservas/<int:id_reserva>/cancelar", methods=["POST"])
@login_obrigatorio
def cancelar_reserva(id_reserva):
    id_usuario = session["id_usuario"]

    conexao = None
    cursor = None

    try:
        conexao = conectar_banco()
        cursor = conexao.cursor()

        cursor.execute("""
                UPDATE reserva
                SET status = 'Cancelada'
                WHERE id_reserva = %s
                    AND id_usuario = %s
                    AND status = 'Confirmada'
                    """, (id_reserva, id_usuario))
        if cursor.rowcount == 0:
            conexao.rollback()

            flash("Reserva não encontrada", "warning")

            return redirect( url_for("minhas_reservas"))

        conexao.commit()

        flash("Reserva cancelada com sucesso!", "success")
        return redirect( url_for("minhas_reservas"))

    except Exception:
        if conexao is not None:
            conexao.rollback()
            app.logger.exception("Erro ao cancelar a reserva")
            flash("Não foi possivel cancelar a reserva", "danger")
            return redirect( url_for("minhas_reservas"))
    finally:
        if cursor is not None:
            cursor.close()
        if conexao is not None:
            conexao.close()

@app.route("/todas_reservas")
@perfil_obrigatorio(SUPERUSUARIO, ADMINISTRATIVO)
def todas_reservas():
    conexao = None
    cursor = None
    try:
        conexao = conectar_banco()
        cursor = conexao.cursor(dictionary=True)
        cursor.execute("""
                SELECT
                    r.id_reserva,
                    u.nome AS nome,
                    s.nome_sala AS nome_sala,
                    r.data_reserva,
                    r.horario_inicio,
                    r.horario_fim,
                    r.finalidade,
                    r.status
                    FROM reserva r
                    INNER JOIN usuario u
                        ON r.id_usuario = u.id_usuario
                    INNER JOIN sala s
                        ON r.id_sala = s.id_sala
                    ORDER BY
                        r.data_reserva DESC,
                        r.horario_inicio DESC
                    """)
        reservas = cursor.fetchall()
        return render_template("todas_reservas.html", reservas=reservas)

    except Exception:
        app.logger.exception(
            "Erro ao consultar todas as reservas.", "danger"
        )
        flash("Não foi possivel consultar as reservas.", "danger")
        return redirect(url_for("dashboard"))
    finally:
        if cursor is not None:
            cursor.close()

        if conexao is not None:
            conexao.close()

@app.route("/usuarios")
@perfil_obrigatorio(SUPERUSUARIO)
def listar_usuarios():
    conexao = conectar_banco()
    cursor = conexao.cursor(dictionary=True)
    try:
        cursor.execute("""
                SELECT
                    u.id_usuario,
                    u.nome,
                    u.email,
                    u.ativo,
                    p.nome AS nome_perfil
                FROM usuario u
                INNER JOIN perfil p
                    ON u.id_perfil = p.id_perfil
                ORDER BY u.nome
                """)
        usuarios = cursor.fetchall()
        return render_template("usuarios.html", usuarios=usuarios)
    finally:
        cursor.close()
        conexao.close()

@app.route("/usuarios/cadastrar", methods=["GET", "POST"])
@perfil_obrigatorio(SUPERUSUARIO)
def cadastrar_usuario():
    conexao = conectar_banco()
    cursor = conexao.cursor(dictionary=True)

    try:
        cursor.execute("""
                SELECT id_perfil, nome
                FROM perfil
                ORDER BY id_perfil
            """)
        perfis = cursor.fetchall()

        if request.method == "POST":
            nome = request.form.get("nome", "").strip()
            email = request.form.get("email", "").strip().lower()
            senha = request.form.get("senha", "")
            id_perfil = request.form.get("id_perfil", type=int)

            if not all([nome, email, senha, id_perfil]):
                flash("Preencha todos os campos", "warning")
                return redirect(request.url)
            if len(nome) > 100 or len(email) > 120:
                flash("Nome ou e-mail muito longo.", "warning")
                return redirect(request.url)
            if "@" not in email:
                flash("Informe um e-mail válido.","warning")
                return redirect(request.url)
            if id_perfil not in [
                p["id_perfil"] for p in perfis
            ]:
                flash("Perfil inválido", "warning")
                return redirect(request.url)
            if len(senha) < 8:
                flash("A senha deve possui pelo menos 8 caracteres.", "warning")
                return redirect(request.url)
            senha_hash = generate_password_hash(senha)

            cursor.execute("""
                    INSERT INTO usuario
                        (id_perfil, nome, email, senha, ativo)
                    VALUES
                        (%s, %s, %s, %s, 1)
                    """, (id_perfil, nome, senha_hash))
            conexao.commit()
            flash("Usuário cadastrado com sucesso!","success")
            return redirect(url_for("lista_usuario"))
        return render_template("cadastrar_usuario.html", perfis=perfis)

    except IntegrityError as erro:
        conexao.roolback()
        if erro.errno == 1062:
            flash("este e-mail já está cadastrado.","warning")
        else:
            app.logger.exception("Erro de integridade")
            flash("Não foi possivel cadastrar.","danger")
        return redirect(request.url)
    finally:
        cursor.close()
        conexao.close()

@app.route("/usuarios/<int:id_usuario>/editar", methods=["GET", "POST"])
@perfil_obrigatorio(SUPERUSUARIO)
def editar_usuario(id_usuario):
    conexao = conectar_banco()
    cursor = conexao.cursor(dictionary=True)

    try:
        cursor.execute("""
                SELECT id_perfil, nome
                FROM perfil
                WHERE id_perfil = 1
                FOR UPDATE
            """)
        cursor.fetchone()

        #Busca o usuario
        cursor.execute("""
                SELECT id_usuario, id_perfil, nome, email, ativo
                FROM usuario
                WHERE id_usuario = %s""", (id_usuario,))
        usuario = cursor.fetchone()

        if usuario is None:
            flash("Usuário não encontrado", "danger")
            return redirect(url_for("listar_usuarios"))

        #Busca de perfis
        cursor.execute("""
                    SELECT id_perfil, nome
                    FROM perfil
                    ORDER BY id_perfil
                    """)
        perfis = cursor.fetchall()

        if request.method == "POST":
            nome = request.form.get("nome", "").strip()
            email = request.form.get("email", "").strip().lower()
            id_perfil = request.form.get("id_perfil", type=int)

            if not all([nome, email, id_perfil]):
                flash("Preencha todos os campos", "warning")
                return redirect(request.url)
            if len(nome) > 100 or len(email) > 120:
                flash("Nome ou e-mail muito longo.", "warning")
                return redirect(request.url)
            if id_perfil not in [
                p["id_perfil"] for p in perfis
            ]:
                flash("Perfil inválido", "warning")
                return redirect(request.url)
            if (id_usuario == session["id_usuario"] and id_perfil != SUPERUSUARIO):
                flash("Você não pode remever seu próprio perfil.", "warning")
                return redirect(request.url)

            if(usuario["ativo"] == 1 and usuario["id_perfil"] == SUPERUSUARIO and id_perfil != SUPERUSUARIO):
                cursor.execute("""
                        SELECT COUNT(*) AS total
                        FROM usuario
                        WHERE id_perfil = 1 AND ativo = 1
                        """)
                if cursor.fetchone()["total"] <= 1:
                    flash("Mantenha pelo menos um SUPERUSUARIO ativo", "warning")
                    return redirect(request.url)

                cursor.execute("""
                        UPDATE usuario
                            SET id_perfil = %s,
                                nome = %s,
                                email = %s
                            WHERE id_usuario = %s
                        """,(nome, id_perfil,email, id_usuario))
                conexao.commit()

                if id_usuario == session["id_usuario"]:
                    session["nome"] = nome
                    flash("Usário atualizado com sucesso!", "success")
                    return redirect(url_for("listar_usuarios"))

                return render_template("editar_usuario.html", usuario=usuario, perfis=perfis)

    except IntegrityError as erro:
        conexao.roolback()
        if erro.errno == 1062:
            flash("este e-mail já está em uso.","warning")
        else:
            app.logger.exception("Erro de integridade")
            flash("Não foi possivel atualizar.","danger")
        return redirect(request.url)
    finally:
        cursor.close()
        conexao.close()       

@app.route("/usuaris/<int:id_usuario>/status", methods=["POST"])
@perfil_obrigatorio(SUPERUSUARIO)
def alterar_status_usuario(id_usuario):
    if id_usuario == session["id_usuario"]:
        flash("você nao pode desativar sua propria conta", "warning")
        return redirect(url_for("listar_usuarios"))

    conexao = conectar_banco()
    cursor = conexao.cursor(dictionary=True)

    try:
        cursor.execute("""
            SELECT id_perfil FROM perfil WHERE id_perfil = 1 FOR UPDATE
        """)
        cursor.fetchone()

        cursor.execute("""
            SELECT id_perfil, ativo 
            FROM usuario
            Where id_usuario = %s
        """, (id_usuario,))
        usuario = cursor.fetchone()

        if usuario is None:
            flash("Usuario nao encontrado","danger")
            return redirect(url_for("listar_usuarios"))
        if usuario["ativo"] == 1:
            novo_status = 0
        else:
            novo_status = 1

        if(novo_status == 0 and usuario["id_perfil"] == SUPERUSUARIO):
            cursor.execute("""
                SELECT COUNT(*) AS total
                FROM usuario
                WHERE id_perfil = 1 AND ativo = 1
            """)
            if cursor.fetchone()["total"] <= 1:
                flash("Nao é possivel desativar o ultimo SUPERUSUARIO","warning")
                return redirect(url_for("listar_usuarios"))

        cursor.execute("""
                UPDATE usuario = %s
                SET ativo = %s
                WHERE id_usuario = %s
            """, (novo_status, id_usuario))
        conexao.commit()
        flash("Status do usuario alterado com sucesso", "success")
        return redirect(url_for("listar_usuarios"))
    finally:
        cursor.close()
        conexao.close()


@app.route(
    "/usuarios/<int:id_usuario>/senha",
    methods=["GET", "POST"]
)
@perfil_obrigatorio(SUPERUSUARIO)
def redefinir_senha(id_usuario):

    conexao = conectar_banco()

    cursor = conexao.cursor(dictionary=True)

    try:

        cursor.execute("""
            SELECT id_usuario, nome
            FROM usuario
            WHERE id_usuario = %s
        """, (id_usuario,))

        usuario = cursor.fetchone()

        if usuario is None:

            flash("Usuário não encontrado.", "danger")

            return redirect(url_for("listar_usuarios"))

        if request.method == "POST":

            senha = request.form.get("senha", "")

            confirmar = request.form.get(
                "confirmar_senha", ""
            )

            if len(senha) < 8:

                flash(
                    "A senha deve ter pelo menos 8 caracteres.",
                    "warning"
                )

                return redirect(request.url)

            if senha != confirmar:

                flash("As senhas não coincidem.", "warning")

                return redirect(request.url)

            senha_hash = generate_password_hash(senha)

            cursor.execute("""
                UPDATE usuario
                SET senha = %s
                WHERE id_usuario = %s
            """, (
                senha_hash,
                id_usuario
            ))

            conexao.commit()

            flash(
                "Senha redefinida com sucesso!",
                "success"
            )

            return redirect(url_for("listar_usuarios"))

        return render_template(
            "redefinir_senha.html",
            usuario=usuario
        )

    finally:

        cursor.close()
        conexao.close()


@app.before_request
def verificar_usuario_ativo():

    if request.endpoint == "static":

        return

    id_usuario = session.get("id_usuario")

    if id_usuario is None:

        return

    conexao = conectar_banco()

    cursor = conexao.cursor(dictionary=True)

    try:

        cursor.execute("""
            SELECT id_perfil, nome, ativo, 
            FROM usuario
            WHERE id_usuario = %s
        """, (id_usuario,))

        usuario = cursor.fetchone()

        if usuario is None or usuario["ativo"] == 0:

            session.clear()

            flash(
                "Sua conta está desativada ou indisponível.",
                "warning"
            )

            return redirect(url_for("login"))

        session["id_perfil"] = usuario["id_perfil"]

        session["nome"] = usuario["nome"]

    finally:

        cursor.close()
        conexao.close()

if __name__ == "__main__":
    app.run(debug=os.getenv('FLASK_DEBUG') == '1')
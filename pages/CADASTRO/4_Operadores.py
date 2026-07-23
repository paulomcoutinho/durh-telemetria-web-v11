# standalone: tela_cadastro_operadores.py → TelaCadastroOperadores
import json
import re
from datetime import date

import streamlit as st
import streamlit.components.v1 as components

from components.auth import require_auth, require_write, check_db_alive
from components.theme import apply_theme
from components.db import run_query, get_conn
from components.auditoria import registrar_auditoria

apply_theme()
require_auth()
require_write()   # acesso restrito: role edicao
check_db_alive()

# ---------------------------------------------------------------------------
# CSS local
# ---------------------------------------------------------------------------
st.markdown("""
<style>
.section-title {
    font-size: 0.8rem;
    font-weight: 700;
    color: var(--ana-muted);
    text-transform: uppercase;
    letter-spacing: 0.08em;
    margin: 1.2rem 0 0.5rem;
    border-bottom: 1px solid var(--ana-border);
    padding-bottom: 4px;
}
.result-box {
    background: var(--ana-primary-xlight);
    border: 1px solid var(--ana-border);
    border-radius: 4px;
    padding: 16px;
    margin: 12px 0;
}
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Cabeçalho
# ---------------------------------------------------------------------------
st.markdown("<h1>Cadastro de Operador</h1>", unsafe_allow_html=True)
st.caption("Novo operador de telemetria — Resolução ANA n. 188/2024")

# ---------------------------------------------------------------------------
# Estado de sessão
# ---------------------------------------------------------------------------
st.session_state.setdefault("cad4.nome_auto",    "")
st.session_state.setdefault("cad4.cnarh_ok",     False)
st.session_state.setdefault("cad4.confirmar",    False)
st.session_state.setdefault("cad4.form_data",    None)
st.session_state.setdefault("cad4.resultado",    None)
st.session_state.setdefault("cad4.dup_nc",       None)   # duplicata por numero_cadastro

# ---------------------------------------------------------------------------
# SQL
# standalone: tela_cadastro_operadores.py → buscar_nome_operador
# ---------------------------------------------------------------------------
_SQL_CNARH = """
    SELECT nome_usuario FROM tb_mapserver_obrigatoriedade
    WHERE numero_cadastro = %s
"""
_SQL_CHECK_EMAIL = """
    SELECT id, nome, email FROM tb_operador_telemetria
    WHERE email = %s LIMIT 1
"""
_SQL_CHECK_NC = """
    SELECT id, nome, email FROM tb_operador_telemetria
    WHERE numero_cadastro = %s LIMIT 1
"""
# standalone: cadastrar() — INSERT em 4 tabelas em transação
_SQL_INSERT_OP = """
    INSERT INTO tb_operador_telemetria (nome, numero_cadastro, email, data)
    VALUES (%s, %s, %s, %s) RETURNING id
"""
_SQL_INSERT_INTERF = """
    INSERT INTO tb_interferencia (codigo_interferencia, nome_usuario, numero_cadastro)
    VALUES ('TESTE', %s, 'TESTE') RETURNING id
"""
# standalone: obter_proximo_rotulo
_SQL_PROXIMO_ROTULO = """
    SELECT COALESCE(MAX(CAST(SUBSTRING(rotulo FROM '[0-9]+$') AS INTEGER)), 0)
    FROM tb_intervencao WHERE rotulo LIKE '999%%'
"""
# standalone: cadastrar_medidor_ficticio — valores fixos
_SQL_INSERT_INTERV = """
    INSERT INTO tb_intervencao (
        modo_transmissao_id, vazao_nominal, potencia, rotulo, tipo_medidor_id,
        operador_telemetria, longitude, latitude, material_tubulacao_id,
        espessura_tubulacao, diametro_tubulacao, shape
    ) VALUES (6, 0, 0, %s, 1, %s, NULL, NULL, 5, 0, 0, NULL) RETURNING id
"""
# standalone: cadastrar_intervencao_interferencia
_SQL_INSERT_II = """
    INSERT INTO tb_intervencao_interferencia (intervencao_id, interferencia_id)
    VALUES (%s, %s)
"""
_SQL_UPDATE_EMAIL = "UPDATE tb_operador_telemetria SET email = %s WHERE id = %s"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _validar_email(email: str) -> bool:
    return bool(re.match(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$", email))


def _executar_cadastro(nome: str, numero_cadastro, email: str, data_cad) -> tuple:
    """
    Executa o cadastro completo em transação única.
    standalone: TelaCadastroOperadores.cadastrar() — 4 INSERTs em sequência.
    Retorna (operador_id, rotulo).
    """
    with get_conn(write=True) as conn:
        with conn.cursor() as cur:
            # 1 — tb_operador_telemetria
            cur.execute(_SQL_INSERT_OP, (nome, numero_cadastro, email, data_cad))
            operador_id = cur.fetchone()[0]

            # 2 — tb_interferencia (registro de teste)
            cur.execute(_SQL_INSERT_INTERF, (nome,))
            interferencia_id = cur.fetchone()[0]

            # 3 — próximo rótulo 999xxx
            cur.execute(_SQL_PROXIMO_ROTULO)
            max_val = cur.fetchone()[0]
            rotulo = f"999{(max_val + 1) % 1000:03d}"

            # 4 — tb_intervencao (medidor fictício)
            cur.execute(_SQL_INSERT_INTERV, (rotulo, operador_id))
            intervencao_id = cur.fetchone()[0]

            # 5 — tb_intervencao_interferencia
            cur.execute(_SQL_INSERT_II, (intervencao_id, interferencia_id))

    return operador_id, rotulo


def _gerar_template_email(email_op: str, rotulo: str) -> str:
    """
    standalone: TelaCadastroOperadores.copiar_texto_operador_email()
    Gera o texto do e-mail institucional pós-cadastro.
    """
    return (
        "Senhor(a),\n"
        "Informamos que o seu cadastro de operador de telemetria foi realizado.\n\n"
        f"Usuário/Operador: {email_op}\n"
        "Senha: 123456\n"
        f"ID_teste: {rotulo}\n\n"
        "Acesse o link abaixo e realize a troca de senha:\n"
        "https://sso.snirh.gov.br/realms/ana/account/#/security/signingin\n\n"
        "Para testar o envio de dados utilize o ID_teste informado acima e as "
        "orientações do documento anexo.\n\n"
        "Observe orientações e padrões de dados em https://automonitoramento.ana.gov.br "
        "e em https://telemetria.snirh.gov.br\n\n"
        "Após realizar a alteração de senha e testes de envio, preencha o cadastro de "
        "medidores reais para as outorgas com obrigatoriedade à telemetria no formulário "
        "disponível no portal https://automonitoramento.ana.gov.br\n\n"
        "Atenciosamente,"
    )


def _render_botao_copiar_email(texto: str, key: str) -> None:
    texto_js = json.dumps(texto)
    components.html(
        f"""
        <style>
        html, body {{
            margin: 0;
            padding: 0;
            overflow: hidden;
        }}
        #btn_{key} {{
            width: 100%;
            min-height: 38px;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            padding: 0.25rem 0.75rem;
            border: 0;
            border-radius: 4px;
            background: #165ABF;
            color: #FFFFFF;
            font-family: Rawline, "Open Sans", "Segoe UI", sans-serif;
            font-size: 1rem;
            font-weight: 600;
            line-height: 1.6;
            cursor: pointer;
            transition: background 0.15s ease;
        }}
        #btn_{key}:hover {{
            background: #0C3F8A;
        }}
        </style>
        <button id="btn_{key}">
            Copiar para e-mail
        </button>
        <div id="msg_{key}" style="font-family:Rawline, Open Sans, Segoe UI, sans-serif;
             color:#168821;font-size:12px;margin-top:6px;min-height:16px;"></div>
        <script>
        const textoRelatorio = {texto_js};
        const btn = document.getElementById("btn_{key}");
        const msg = document.getElementById("msg_{key}");
        async function copiarTexto() {{
          try {{
            await navigator.clipboard.writeText(textoRelatorio);
            msg.textContent = "Texto copiado para a área de transferência.";
          }} catch (err) {{
            const area = document.createElement("textarea");
            area.value = textoRelatorio;
            document.body.appendChild(area);
            area.focus();
            area.select();
            document.execCommand("copy");
            area.remove();
            msg.textContent = "Texto copiado para a área de transferência.";
          }}
        }}
        btn.addEventListener("click", copiarTexto);
        </script>
        """,
        height=62,
    )


# ===========================================================================
# RESULTADO PÓS-CADASTRO (exibe e encerra o fluxo)
# ===========================================================================
resultado = st.session_state.get("cad4.resultado")
if resultado:
    st.success(f"Operador **{resultado['nome']}** cadastrado com sucesso!")

    st.markdown(
        f'<div class="result-box">'
        f"<b>Nome:</b> {resultado['nome']}<br>"
        f"<b>E-mail:</b> {resultado['email']}<br>"
        f"<b>ID de teste (rótulo medidor fictício):</b> <code>{resultado['rotulo']}</code>"
        f"</div>",
        unsafe_allow_html=True,
    )

    st.markdown('<div class="section-title">Modelo de E-mail para o Operador</div>',
                unsafe_allow_html=True)
    template = _gerar_template_email(resultado["email"], resultado["rotulo"])
    st.text_area("Copie o texto abaixo e envie ao operador:",
                 value=template, height=300, key="cad4_template_txt")
    col_copy, col_dl, _ = st.columns([1.3, 1, 3.7])
    with col_copy:
        _render_botao_copiar_email(template, f"cad4_email_{resultado['rotulo']}")
    with col_dl:
        st.download_button(
            "Baixar como .txt",
            data=template.encode("utf-8"),
            file_name=f"email_operador_{resultado['rotulo']}.txt",
            mime="text/plain",
            key="cad4_dl_email",
            use_container_width=True,
        )

    st.divider()
    if st.button("Novo cadastro", key="cad4_btn_novo"):
        for k in list(st.session_state.keys()):
            if k.startswith("cad4."):
                del st.session_state[k]
        st.rerun()

    st.stop()


# ===========================================================================
# FORMULÁRIO DE CADASTRO
# standalone: TelaCadastroOperadores.initUI + verificar_campos + cadastrar
# ===========================================================================
st.markdown('<div class="section-title">Tipo de Operador</div>', unsafe_allow_html=True)

# standalone: radio_sim / radio_nao — "O operador é o próprio usuário de água?"
modo = st.radio(
    "O operador é o próprio usuário de água?",
    ["Não — operador terceirizado", "Sim — operador é o próprio usuário de água"],
    horizontal=True,
    key="cad4_modo",
)
is_proprio = modo.startswith("Sim")

# ---------------------------------------------------------------------------
# Modo "Próprio usuário" — busca CNARH
# standalone: buscar_nome_operador_auto (dispara ao perder foco do campo CNARH)
# ---------------------------------------------------------------------------
if is_proprio:
    st.markdown('<div class="section-title">Busca por CNARH</div>', unsafe_allow_html=True)
    st.caption(
        "O nome do operador será preenchido automaticamente a partir do código CNARH "
        "cadastrado na base de dados."
    )
    c_cnarh, c_btn = st.columns([3, 1])
    with c_cnarh:
        cnarh_val = st.text_input(
            "Código CNARH *",
            placeholder="Ex: 310005248163",
            max_chars=15,
            key="cad4_cnarh",
        )
    with c_btn:
        st.markdown("<br>", unsafe_allow_html=True)
        btn_buscar_cnarh = st.button("Buscar nome", key="cad4_btn_cnarh",
                                     use_container_width=True)

    if btn_buscar_cnarh:
        if len(cnarh_val.strip()) < 10:
            st.error("O código CNARH deve ter pelo menos 10 dígitos.")
            st.session_state["cad4.nome_auto"] = ""
            st.session_state["cad4.cnarh_ok"]  = False
        else:
            try:
                res = run_query(_SQL_CNARH, (cnarh_val.strip(),), fetchall=False)
                if res:
                    st.session_state["cad4.nome_auto"] = res[0]
                    st.session_state["cad4.cnarh_ok"]  = True
                    st.success(f"Nome encontrado: **{res[0]}**")
                else:
                    st.session_state["cad4.nome_auto"] = ""
                    st.session_state["cad4.cnarh_ok"]  = False
                    st.warning(
                        f"O código CNARH **{cnarh_val}** não foi encontrado na base de dados. "
                        "Verifique o número e tente novamente."
                    )
            except Exception as exc:
                st.error(f"Erro na busca CNARH: {exc}")
                st.session_state["cad4.cnarh_ok"] = False

    nome_auto = st.session_state.get("cad4.nome_auto", "")
    st.text_input(
        "Nome (preenchido automaticamente via CNARH)",
        value=nome_auto,
        disabled=True,
        key="cad4_nome_auto_display",
        help="Preenchido automaticamente após a busca pelo CNARH.",
    )
    nome      = nome_auto
    num_cad   = None   # outorgado: sem numero_cadastro (standalone: numero_cadastro = None)

# ---------------------------------------------------------------------------
# Modo "Terceirizado" — preenchimento manual
# standalone: radio_nao — campos editáveis
# ---------------------------------------------------------------------------
else:
    st.markdown('<div class="section-title">Dados do Operador</div>', unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    with c1:
        nome = st.text_input(
            "Nome Completo *",
            placeholder="Nome do operador de telemetria",
            key="cad4_nome",
        )
    with c2:
        cpf_cnpj = st.text_input(
            "CPF / CNPJ *",
            placeholder="Apenas números",
            max_chars=15,
            key="cad4_cpf",
        )
    cnarh_val = ""
    num_cad   = cpf_cnpj.strip() or None

# ---------------------------------------------------------------------------
# Campos comuns
# ---------------------------------------------------------------------------
st.markdown('<div class="section-title">Contato e Data</div>', unsafe_allow_html=True)
c1, c2 = st.columns(2)
with c1:
    email = st.text_input(
        "E-mail de contato *",
        placeholder="exemplo@email.com",
        key="cad4_email",
    )
with c2:
    data_cad = st.date_input(
        "Data do cadastro",
        value=date.today(),
        key="cad4_data",
        format="DD/MM/YYYY",
    )

# ---------------------------------------------------------------------------
# Botões de ação
# ---------------------------------------------------------------------------
c_cad, c_lim, _ = st.columns([1, 1, 4])
with c_cad:
    btn_cadastrar = st.button("Cadastrar", type="primary", key="cad4_btn_cad",
                              use_container_width=True)
with c_lim:
    btn_limpar = st.button("Limpar", key="cad4_btn_lim", use_container_width=True)

if btn_limpar:
    for k in ["cad4.nome_auto", "cad4.cnarh_ok", "cad4.confirmar",
              "cad4.form_data", "cad4.dup_nc"]:
        st.session_state[k] = (False if "ok" in k or "conf" in k else
                               None if "data" in k or "dup" in k else "")
    st.rerun()

# ---------------------------------------------------------------------------
# Validação e confirmação
# standalone: verificar_campos + cadastrar (blocos de validação pré-INSERT)
# ---------------------------------------------------------------------------
if btn_cadastrar:
    erros = []

    if is_proprio:
        if not cnarh_val.strip():
            erros.append("O código CNARH é obrigatório.")
        elif not st.session_state.get("cad4.cnarh_ok") or not nome.strip():
            erros.append("Realize a busca pelo CNARH antes de cadastrar.")
    else:
        if not nome.strip():
            erros.append("O campo Nome é obrigatório.")
        if not num_cad:
            erros.append("O campo CPF/CNPJ é obrigatório para operador terceirizado.")

    if not email.strip():
        erros.append("O campo E-mail é obrigatório.")
    elif not _validar_email(email.strip()):
        erros.append("Formato de e-mail inválido.")

    if erros:
        for e in erros:
            st.error(e)
    else:
        # Verificação de duplicidade por e-mail
        try:
            dup_email = run_query(_SQL_CHECK_EMAIL, (email.strip(),), fetchall=False)
            if dup_email:
                st.warning(
                    f"Já existe um operador cadastrado com o e-mail **{email.strip()}**: "
                    f"**{dup_email[1]}**. Verifique os dados e tente com outro e-mail."
                )
            else:
                # Verificação de duplicidade por numero_cadastro
                dup_nc = None
                if num_cad:
                    dup_nc = run_query(_SQL_CHECK_NC, (num_cad,), fetchall=False)

                if dup_nc:
                    # Oferecer atualização de e-mail (standalone: dialog "Deseja atualizar?")
                    st.session_state["cad4.dup_nc"] = {
                        "id": dup_nc[0], "nome": dup_nc[1], "email_ant": dup_nc[2],
                        "email_novo": email.strip(),
                    }
                else:
                    # Tudo OK — armazena dados para confirmação
                    st.session_state["cad4.form_data"] = {
                        "nome": nome.strip(),
                        "numero_cadastro": num_cad,
                        "email": email.strip(),
                        "data": data_cad,
                        "is_proprio": is_proprio,
                    }
                    st.session_state["cad4.confirmar"] = True

        except Exception as exc:
            st.error(f"Erro ao verificar duplicidade: {exc}")

# ---------------------------------------------------------------------------
# Fluxo: duplicata por numero_cadastro — oferecer atualizar e-mail
# standalone: cadastrar() → QMessageBox.question → UPDATE email
# ---------------------------------------------------------------------------
dup_nc = st.session_state.get("cad4.dup_nc")
if dup_nc:
    st.warning(
        f"Já existe um operador cadastrado com este CPF/CNPJ:\n\n"
        f"**Nome:** {dup_nc['nome']}  \n"
        f"**E-mail atual:** {dup_nc['email_ant']}\n\n"
        "Deseja atualizar o e-mail do cadastro existente?"
    )
    c_sim, c_nao, _ = st.columns([1, 1, 4])
    with c_sim:
        if st.button("Sim, atualizar e-mail", type="primary", key="cad4_dup_sim"):
            try:
                with get_conn(write=True) as conn:
                    with conn.cursor() as cur:
                        cur.execute(_SQL_UPDATE_EMAIL, (dup_nc["email_novo"], dup_nc["id"]))
                        # Recupera rótulo do medidor fictício já existente
                        cur.execute(
                            "SELECT rotulo FROM tb_intervencao"
                            " WHERE operador_telemetria = %s LIMIT 1",
                            (dup_nc["id"],),
                        )
                        row = cur.fetchone()
                        rotulo_ex = row[0] if row else "N/A"
                registrar_auditoria("EDICAO_OPERADOR", objeto=f"id={dup_nc['id']}",
                                    detalhe="atualização de e-mail")
                st.success(
                    f"E-mail de **{dup_nc['nome']}** atualizado para **{dup_nc['email_novo']}**."
                )
                st.session_state["cad4.resultado"] = {
                    "nome": dup_nc["nome"],
                    "email": dup_nc["email_novo"],
                    "rotulo": rotulo_ex,
                }
                st.session_state["cad4.dup_nc"] = None
                st.rerun()
            except Exception as exc:
                st.error(f"Erro ao atualizar e-mail: {exc}")
    with c_nao:
        if st.button("Cancelar", key="cad4_dup_nao"):
            st.session_state["cad4.dup_nc"] = None
            st.rerun()

# ---------------------------------------------------------------------------
# Confirmação de cadastro
# standalone: QMessageBox.question "ATENÇÃO! Confirma o cadastro?"
# ---------------------------------------------------------------------------
if st.session_state.get("cad4.confirmar"):
    fd = st.session_state["cad4.form_data"]
    st.divider()
    st.markdown("**Confirma o cadastro com os dados abaixo?**")
    st.markdown(
        f"- **Nome:** {fd['nome']}  \n"
        f"- **CPF/CNPJ:** {fd['numero_cadastro'] or 'Não aplicável (outorgado)'}  \n"
        f"- **E-mail:** {fd['email']}  \n"
        f"- **Data:** {fd['data'].strftime('%d/%m/%Y')}"
    )

    c_sim, c_nao, _ = st.columns([1, 1, 4])
    with c_sim:
        if st.button("Sim, cadastrar", type="primary", key="cad4_conf_sim"):
            try:
                op_id, rotulo = _executar_cadastro(
                    fd["nome"], fd["numero_cadastro"], fd["email"], fd["data"]
                )
                registrar_auditoria("CADASTRO_OPERADOR", objeto=f"id={op_id}",
                                    detalhe=fd["nome"])
                st.session_state["cad4.resultado"] = {
                    "nome": fd["nome"],
                    "email": fd["email"],
                    "rotulo": rotulo,
                }
                st.session_state["cad4.confirmar"] = False
                st.session_state["cad4.form_data"] = None
                st.rerun()
            except Exception as exc:
                st.error(f"Erro ao cadastrar: {exc}")
    with c_nao:
        if st.button("Cancelar", key="cad4_conf_nao"):
            st.session_state["cad4.confirmar"] = False
            st.rerun()

# ---------------------------------------------------------------------------
# Rodapé
# ---------------------------------------------------------------------------
st.divider()
st.caption("Campos marcados com * são obrigatórios · Acesso restrito à role edicao")

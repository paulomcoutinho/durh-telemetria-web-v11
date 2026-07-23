# DURH Diária por Telemetria — Web

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-1.35%2B-FF4B4B?style=flat-square&logo=streamlit&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-13%2B%2FPostGIS-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![Plotly](https://img.shields.io/badge/Plotly-gráficos-3F4F75?style=flat-square)
![Leaflet](https://img.shields.io/badge/Leaflet-mapa-199900?style=flat-square&logo=leaflet&logoColor=white)
![Licença](https://img.shields.io/badge/licença-Uso%20Interno%20•%20ANA%2FSFI-B03A2E?style=flat-square)

> **SFI / Agência Nacional de Águas e Saneamento Básico (ANA)**  
> Versão web **1.1.0** · Julho/2026 · Resolução ANA n. 188/2024

O **DURH Diária por Telemetria — Web** é a versão Streamlit do sistema de cadastro, gestão e monitoramento de medidores de uso da água, construída para representar na web as funcionalidades essenciais da versão standalone em PyQt.

---

## Conformidade e Proteção de Dados (LGPD)

A aplicação trata dados pessoais no exercício das competências legais da ANA e para execução de política pública relacionada ao acompanhamento do uso de recursos hídricos, em conformidade com a Lei n. 13.709/2018 (LGPD), especialmente art. 7º, II/III, art. 23 e art. 46.

**Dados tratados**

| Categoria | Exemplos |
|---|---|
| Dados de usuários de recursos hídricos | Nome, CNARH, empreendimento, interferência/outorga |
| Dados de operadores | Nome, CPF/CNPJ, e-mail, vínculo com medidores |
| Dados de medidores | Rótulo, coordenadas, vazão, potência, equipamento, transmissão, UC |
| Dados de telemetria | Consumo diário, vazão, leituras de 15 minutos, duração |
| Dados geoespaciais | Geometria de interferências, UAM, obrigatoriedade, webservices ANA |

**Medidas implementadas**

- Autenticação web via Keycloak/OIDC.
- Controle de acesso por roles do client Keycloak e contas técnicas PostgreSQL da web.
- Sessão temporária por cookie (`durh_session`) com TTL de 8 horas.
- A sessão web não armazena credenciais PostgreSQL humanas.
- Senha Oracle do ETL solicitada a cada execução e descartada após uso.
- Ações sensíveis restritas ao perfil de escrita.
- Auditoria em operações relevantes por meio de `components/auditoria.py`.
- Exportações identificadas por nome, período, CNARH/interferência quando aplicável.
- Exclusão em lote mantida como item recolhido por padrão e com confirmação.

> Arquivos exportados podem conter dados pessoais e devem ser armazenados e descartados conforme política interna da SFI/ANA.

---

## Sumário

1. [Visão Geral](#1-visão-geral)
2. [Requisitos](#2-requisitos)
3. [Configuração e Execução](#3-configuração-e-execução)
4. [Estrutura de Arquivos](#4-estrutura-de-arquivos)
5. [Arquitetura](#5-arquitetura)
6. [Autenticação e Perfis](#6-autenticação-e-perfis)
7. [Módulos Principais](#7-módulos-principais)
8. [Monitoramento](#8-monitoramento)
9. [Cadastro e Cadastrados](#9-cadastro-e-cadastrados)
10. [Mapa e Webservices](#10-mapa-e-webservices)
11. [Exportações](#11-exportações)
12. [ETL](#12-etl)
13. [Banco de Dados](#13-banco-de-dados)
14. [Assets e Identidade Visual](#14-assets-e-identidade-visual)
15. [Manutenção](#15-manutenção)
16. [Troubleshooting](#16-troubleshooting)
17. [Referências](#17-referências)

---

## 1. Visão Geral

A versão web do DURH Diária por Telemetria centraliza, em uma interface Streamlit, funcionalidades de:

- consulta e monitoramento de medidores;
- comparação de consumo medido versus volume outorgado;
- visualização mensal, diária e de 15 minutos;
- mapa Leaflet com basemaps e webservices ANA;
- cadastro de operadores e medidores;
- gestão de operadores e medidores cadastrados;
- exportação XLSX/TXT;
- ETL de atualização de bases de obrigatoriedade e volumes outorgados;
- controle por perfil de acesso.

A aplicação busca manter paridade funcional com a versão standalone em pontos críticos, especialmente:

- agrupamento de interferências/outorgas e medidores/intervenções;
- cadastro 1:1, 1:N, N:1 e N:N entre interferências e medidores;
- conversão de vazão e potência;
- validação de medidor existente;
- monitoramento avançado com anomalias;
- exportações individualizadas de telemetria;
- mapa com camadas ANA, legenda, busca e tabela.

---

## 2. Requisitos

### Ambiente

| Item | Requisito |
|---|---|
| Sistema operacional | Windows 10/11 ou ambiente compatível com Python/Streamlit |
| Python | 3.11+ recomendado |
| Banco | PostgreSQL 13+ com PostGIS |
| Rede | VPN institucional ANA quando necessária para RDS, Oracle DW e serviços internos |
| Navegador | Chrome, Edge ou Firefox atual |

### Dependências Python

As dependências estão em `requirements.txt`.

Principais bibliotecas:

| Biblioteca | Uso |
|---|---|
| `streamlit` | Interface web e navegação |
| `psycopg2-binary` | Conexão PostgreSQL |
| `pandas` | Manipulação tabular |
| `plotly` | Gráficos interativos |
| `openpyxl` | Exportação XLSX |
| `requests` | Webservices |
| `python-dotenv` | Variáveis de ambiente |
| `streamlit-folium` / `folium` | Integrações geográficas auxiliares |
| `oracledb` | Opcional, apenas para ETL Oracle DW |
| `authlib` | Validacao criptografica de tokens OIDC/JWT |
| `pytest` | Validacao automatizada da versao de origem; os testes nao integram o pacote minimo |

---

## 3. Configuração e Execução

### Criar ambiente virtual

```powershell
Set-Location 'D:\caminho\para\durh_web_v11'
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### Configurar segredos do Streamlit

Crie ou ajuste `.streamlit/secrets.toml`:

```toml
# PostgreSQL infraestrutura
PG_HOST = "rds-webgis-dev.cjleec14qixz.sa-east-1.rds.amazonaws.com"
PG_PORT = 5432
PG_DB = "telemetria"

# PostgreSQL contas técnicas web
PG_WEB_RO_USER = "durh_web_ro"
PG_WEB_RO_PASSWORD = ""  # Preencher ou injetar por variável de ambiente.
PG_WEB_RW_USER = "durh_web_rw"
PG_WEB_RW_PASSWORD = ""  # Preencher ou injetar por variável de ambiente.

[keycloak]
base_url = "https://sso.snirh.gov.br"
realm = "ana"
client_id = "durh-telemetria"
client_secret = ""
redirect_uri = "http://localhost:8501"
state_secret = ""
```

`state_secret` deve receber um segredo aleatorio forte e estavel, preferencialmente pela variavel de ambiente `OIDC_STATE_SECRET`. Nao versione o valor real. O fallback aleatorio interno atende apenas a uma execucao local com um unico processo; reinicios ou implantacoes multiprocesso exigem segredo compartilhado e armazenamento de estado compativel.

As senhas `PG_WEB_RO_PASSWORD` e `PG_WEB_RW_PASSWORD` são obrigatórias. Sem elas,
a aplicação interrompe a conexão com uma mensagem explícita antes de tentar
autenticar no PostgreSQL.


### Executar

```powershell
streamlit run app.py
```

Por padrão, a aplicação abre em:

```text
http://localhost:8501
```

### Modo desenvolvimento

O modo de desenvolvimento web continua usando Keycloak/OIDC com o realm `ana`, o client `durh-telemetria` e o redirect `http://localhost:8501`. Configure `DURH_DEV_USER` apenas para selecionar o usuário de desenvolvimento autorizado pelo ambiente; isso não transforma credenciais PostgreSQL em login web.

Quando for necessário executar PostgreSQL localmente para infraestrutura/testes, a conexão pode apontar para:

```text
localhost:5432/telemetria_dev
```

Esse banco local é uma dependência de infraestrutura, não um mecanismo de autenticação de usuários web. Usuários web não informam credenciais PostgreSQL.

---

## 4. Estrutura de Arquivos

```text
durh_web_v11/
|
|-- .dockerignore                  # exclusoes do contexto de build
|-- .gitignore                     # exclusoes de controle de versao
|-- README.md                       # documentacao da release
|-- app.py                         # entrypoint Streamlit, login, header, navegação
|-- requirements.txt               # dependências Python
|-- Dockerfile                     # empacotamento container
|
|-- .streamlit/
|   |-- config.toml
|   `-- secrets.toml.example
|
|-- assets/
|   |-- ana.png                    # logotipo ANA usado no header
|   |-- cabeca.png                 # cabeçalho da tela de login
|   |-- splash.png                 # imagem anterior de login
|   `-- icon.png                   # icone do sistema
|
|-- components/
|   |-- auth.py                    # autenticação e controle de perfil
|   |-- oidc.py                    # protocolo OIDC, tokens e logout
|   |-- permissions.py             # roles de client e perfis da aplicacao
|   |-- db.py                      # conexão e execução SQL
|   |-- config.py                  # configuração dev/prod e Oracle
|   |-- session_cookie.py          # cookie de sessão temporária
|   |-- theme.py                   # tema ANA/gov.br, header fixo e CSS global
|   |-- export.py                  # exportações XLSX
|   `-- auditoria.py               # registro de auditoria
|
|-- pages/
|   |-- PRINCIPAL/
|   |   |-- 0_Inicio.py            # cards de entrada por módulo
|   |   |-- 1_Dashboard.py         # indicadores e gráficos de cobertura
|   |   |-- 2_Monitoramento.py     # busca, verificação, gráficos e mapa
|   |   `-- 3_Cadastrados.py       # edição/gestão de operadores e medidores
|   |
|   |-- CADASTRO/
|   |   |-- 4_Operadores.py        # cadastro de operadores
|   |   `-- 5_Medidores.py         # cadastro de medidores
|   |
|   `-- ADMINISTRACAO/
|       `-- 6_ETL.py               # atualização de base ArcGIS/Oracle
|
|-- utils/
|   |-- queries.py                 # SQL compartilhado
|   |-- validators.py              # validações de CPF/CNPJ/e-mail etc.
|   |-- webservices.py             # integrações auxiliares
|   `-- icons.py                   # ícones SVG utilizados no template
|
|-- docs/
|   `-- metodologia_outliers_hidrometros.pdf  # recurso funcional do Monitoramento
```

Testes, SQL e documentos internos permanecem apenas na origem de desenvolvimento; o PDF de metodologia acima e um recurso funcional distribuido com o pacote minimo.

---

## 5. Arquitetura

```text
app.py
  |-- apply_theme()
  |-- restore_session_from_cookie()
  |-- tela de login
  |-- header fixo ANA + DURH Diária por Telemetria
  |-- st.navigation()
      |
      |-- PRINCIPAL
      |   |-- Início
      |   |-- Dashboard
      |   |-- Monitoramento
      |   `-- Cadastrados
      |
      |-- CADASTRO
      |   |-- Operadores
      |   `-- Medidores
      |
      `-- ADMINISTRAÇÃO
          `-- ETL
```

### Padrões de implementação

- Cada página chama `apply_theme()`, `require_auth()` e, quando necessário, `check_db_alive()`.
- Páginas restritas usam `require_write()`.
- O banco é acessado por `components/db.py`.
- O tema global é controlado por `components/theme.py`.
- A navegação é declarada no `app.py` com `st.Page` e `st.navigation`.
- A sessão usa `st.session_state` e cookie temporário controlado por `components/session_cookie.py`.

---

## 6. Autenticação e Perfis

### Login Web

A versão web autentica por Keycloak/OIDC.

- Realm: `ana`
- Client ID: `durh-telemetria`
- Redirect local: `http://localhost:8501`
- Role de leitura: `acesso`
- Role de escrita/administração: `edicao`

Usuários autenticados sem role autorizada no client recebem acesso negado.

### Compatibilidade QGIS e standalone

Nesta fase, apenas a versão web migra para Keycloak/OIDC.

As versões QGIS e standalone `.exe` continuam usando os usuários PostgreSQL `telemetria_ro` e `telemetria_rw`. Não remover, transformar em `NOLOGIN`, trocar senha ou revogar grants desses usuários enquanto esses clientes não forem migrados.

### Sessão

Após login válido:

- um token aleatório é gerado;
- o token é salvo em cookie `durh_session`;
- os dados ficam em cache de recurso Streamlit por até 8 horas;
- ao clicar em **Sair**, o navegador acessa o endpoint de encerramento de sessao do Keycloak na mesma aba;
- a requisicao envia `client_id`, `id_token_hint`, `post_logout_redirect_uri` e um `state` assinado, de uso unico e vinculado a sessao local;
- no retorno do Keycloak, a aplicacao valida o `state`, elimina cookie, cache e identidade local e renderiza a tela publica sem sidebar;
- um novo clique em **Entrar** exige nova autenticacao porque a sessao SSO anterior foi encerrada.

O armazenamento de sessao e de estados consumidos e local ao processo; implantacoes multiprocesso exigem um store TTL compartilhado.

### Perfis

Os perfis web são roles do client Keycloak `durh-telemetria` no realm `ana`:

| Funcionalidade | `acesso` | `edicao` |
|---|---:|---:|
| Início | Sim | Sim |
| Dashboard | Sim | Sim |
| Monitoramento | Sim | Sim |
| Cadastrados | Consulta/Exportação conforme tela | Edição completa |
| Cadastro de Operadores | Não | Sim |
| Cadastro de Medidores | Não | Sim |
| ETL | Não | Sim |
| Exportações | Sim | Sim |
| Exclusões/alterações sensíveis | Não | Sim |

Os nomes PostgreSQL `telemetria_ro` e `telemetria_rw` são equivalentes históricos/legados para os clientes QGIS e standalone; não são perfis de autenticação da aplicação.

As roles são lidas do `access_token`, no claim `resource_access["durh-telemetria"].roles`.
O `id_token` continua sendo usado para validar o fluxo OIDC e o `nonce`.

---

## 7. Módulos Principais

### Início

Arquivo: `pages/PRINCIPAL/0_Inicio.py`

- Apresenta o sistema após login.
- Exibe cards por perfil funcional.
- Respeita o perfil do usuário.
- Usa layout visual institucional ANA/SAMSE.

### Dashboard

Arquivo: `pages/PRINCIPAL/1_Dashboard.py`

- Exibe KPIs de obrigatoriedade e cadastramento.
- Apresenta gráficos de cobertura.
- Permite clique em barras horizontais de UAM para abrir `Monitoramento` já buscando a respectiva UAM.

### Monitoramento

Arquivo: `pages/PRINCIPAL/2_Monitoramento.py`

- Busca por CNARH, usuário, UAM e sistema hídrico.
- Verifica consumo mensal versus volume outorgado.
- Abre detalhes por interferência.
- Exibe gráficos mensal/diário, calendário e leituras de 15 minutos.
- Integra mapa Leaflet.

### Cadastrados

Arquivo: `pages/PRINCIPAL/3_Cadastrados.py`

- Pesquisa operadores e medidores.
- Permite editar dados de medidores e operadores.
- Exporta relatórios.
- Copia relatórios para e-mail.
- Executa reativação/desativação e alteração de operador conforme perfil.

### Cadastro de Operadores

Arquivo: `pages/CADASTRO/4_Operadores.py`

- Cadastra operadores de telemetria.
- Trata fluxo de operador existente.
- Gera relatório textual e cópia para e-mail.

### Cadastro de Medidores

Arquivo: `pages/CADASTRO/5_Medidores.py`

- Cadastra medidores/intervenções.
- Aceita vínculos com uma ou mais interferências/outorgas.
- Mantém paridade com a lógica standalone de cadastro 1:1, 1:N, N:1 e N:N.

### ETL

Arquivo: `pages/ADMINISTRACAO/6_ETL.py`

- Atualiza base de obrigatoriedade via ArcGIS MapServer.
- Opcionalmente executa etapa Oracle DW CNARH40.
- Acesso web restrito à role de client `edicao`, exposta na aplicação como `auth.can_write`.
- A execução no banco usa a conta técnica `durh_web_rw`; `telemetria_rw` permanece somente para QGIS/standalone.

---

## 8. Monitoramento

O Monitoramento concentra a maior parte da paridade com a versão standalone.

### Busca e resultados

- Busca por CNARH, usuário, UAM e sistema hídrico.
- Exibe mensagem quando o critério/valor buscado não retorna resultado.
- Aceita navegação vinda do Dashboard por UAM.
- Seleção de interferência no grid dispara carregamento dos detalhes.
- Refreshes limpam seleções abertas ao trocar interferência, aba ou contexto.

### Verificação consumo vs. outorgado

- Executa comparação mensal entre consumo medido e volume outorgado.
- Mantém apenas o mês mais recente expandido.
- Preserva refresh dos detalhes ao clicar em uma nova linha/interferência.
- Ao abrir detalhes, retoma a aba `Consumo Mensal`.

### Abas de detalhes

As abas usam aparência customizada de tabs:

- `Consumo Mensal`
- `Consumo Diário`
- `Mapa`

Há ícones discretos e monocromáticos nas abas.

### Consumo Mensal

- Gráfico mensal por medidor/interferência.
- Título inclui CNARH e interferência.
- Ao clicar em uma coluna mensal, abre calendário diário.
- Exibe o valor mensal outorgado abaixo do calendário.
- Exporta Excel com nome baseado em CNARH, interferência e ano.

### Consumo Diário

- Gráfico diário por medidor.
- Calendário diário com células destacadas.
- Outliers/anomalias têm borda alaranjada.
- Seleção de dia abre leituras de 15 minutos.
- Botão `Calcular total real do mês` com cor verde musgo/terrosa.
- Ajustes de anomalia são virtuais: não excluem dados do banco.

### Leituras de 15 minutos

- Exibição tabular por medidor e dia.
- Exportação TXT individualizada por medidor quando há múltiplos medidores.
- Exportação separada em abas:
  - `Dados diários`
  - `Leituras a cada 15 minutos`
- Atualização correta da data ao trocar dia pelo calendário ou colunas do gráfico.

### Exclusão por período

- Item `Exclusão em lote de registros de telemetria (irreversível)` permanece recolhido por padrão.
- Acesso restrito ao perfil de escrita.
- Mantém fluxo de confirmação antes de operação sensível.

---

## 9. Cadastro e Cadastrados

### Relação entre termos

A lógica segue a versão standalone:

| Termo operacional | Equivalente |
|---|---|
| Medidor | Intervenção (`tb_intervencao`) |
| Interferência | Outorga/interferência CNARH |

Relações suportadas:

| Caso | Descrição |
|---|---|
| 1:1 | Uma interferência com um medidor |
| 1:N | Uma interferência com múltiplos medidores |
| N:1 | Múltiplas interferências agrupadas com um medidor |
| N:N | Múltiplas interferências agrupadas com múltiplos medidores |

### Cadastro de medidor existente

Quando um medidor já existe:

- o sistema não deve avançar até confirmação final sem alertar a pré-existência;
- a mensagem orienta o cadastrador a acessar `Cadastrados` para atualização com mais controle;
- opções seguem o fluxo da versão standalone: atualizar, cadastrar mais ou cancelar, conforme contexto.

### Múltiplos medidores

O fluxo de `Múltiplos medidores` respeita:

- quantitativo definido no combobox;
- geração de rótulos sequenciais;
- vínculo correto com uma interferência ou grupo de interferências;
- criação de múltiplas intervenções quando são medidores distintos;
- não duplicação indevida de uma mesma intervenção em caso N:1.

### Edição em Cadastrados

Em `pages/PRINCIPAL/3_Cadastrados.py`, a edição de medidores inclui lógica equivalente às funções standalone:

- `processar_vazao()`
- `processar_potencia()`

Conversões:

| Campo | Entrada | Salvo como |
|---|---|---|
| Vazão | `m³/s` | `m³/s`, sem conversão |
| Vazão | `m³/h` | convertido para `m³/s` |
| Potência | `kW` | `kW`, sem conversão |
| Potência | `cv` | convertido para `kW` |

O usuário pode editar vazão e potência de forma independente. Ao selecionar `cv` ou `m³/h`, a conversão ocorre mesmo quando o valor numérico digitado é igual ao valor inicialmente exibido.

### Confirmação de alterações

Ao salvar alterações de medidor:

1. O sistema monta a lista de alterações.
2. Exibe confirmação antes do `UPDATE`.
3. O usuário confirma ou cancela.
4. Após sucesso, os dados permanecem exibidos.
5. As unidades retornam ao padrão `m³/s` e `kW`.

---

## 10. Mapa e Webservices

O mapa do Monitoramento é implementado diretamente em `2_Monitoramento.py` com Leaflet.

### Basemaps

Ordem atual:

1. `ESRI World Imagery`
2. `OpenStreetMap`
3. `Google Satellite Hybrid`

O mapa inicia com `ESRI World Imagery`.

### Interface

- Borda discreta em azul terroso no componente Leaflet.
- Balão azul de contagem de medidores removido.
- Tabela, legenda e busca mantidas no próprio componente.
- Legenda e controles seguem padrão discreto para não poluir a tela.

### Camadas e serviços

O mapa trabalha com:

- medidores selecionados;
- obrigatoriedade de automonitoramento;
- interferências CNARH;
- UAM;
- CAR domínio privado quando aplicável;
- consultas a MapServer/SNIRH.

### Navegação a partir de Cadastrados

Ao clicar em `Ver no mapa` em cadastros/medidores:

- o sistema direciona para `Monitoramento`;
- aciona a aba `Mapa`;
- carrega os medidores/interferências relacionados.

---

## 11. Exportações

### Excel

Exportações XLSX foram ajustadas para nomes informativos.

Exemplos:

```text
ALERTA_CONSUMO_Junho_20260623_1430.xlsx
ALERTA_CONSUMO_3_periodos_20260623_1430.xlsx
330005019444_869876_consumo_mensal_2026_23062026_1430.xlsx
330005019444_869876_consumo_diario_junho2026_23062026_1430.xlsx
```

### TXT diário

Disponível quando há contexto diário selecionado:

- coluna mensal no gráfico mensal;
- coluna/dia no gráfico diário.

### TXT de 15 minutos

Disponível quando há dia selecionado:

- célula diária no calendário;
- coluna diária no gráfico diário.

Quando há múltiplos medidores, a exportação 15 minutos gera TXT individualizado por medidor, seguindo o comportamento da versão standalone.

Exemplo:

```text
330005019444_869876_PBS_004_1_consumo_15min_20260601_20260601.txt
330005019444_869876_PBS_004_2_consumo_15min_20260601_20260601.txt
```

### Exportar imagem

A exportação de imagem do gráfico não foi duplicada na aplicação porque o próprio Streamlit/Plotly já disponibiliza ferramenta nativa de exportação para PNG no componente gráfico.

---

## 12. ETL

Arquivo: `pages/ADMINISTRACAO/6_ETL.py`

O ETL é equivalente ao fluxo da versão standalone `widget_atualizacao_base.py`.

### Etapa 1

```text
ArcGIS MapServer -> tb_mapserver_obrigatoriedade
```

Características:

- paginação com `PAGE_SIZE = 2000`;
- retentativas com backoff;
- criação/limpeza de tabela;
- índices;
- enriquecimento espacial com BAF e UAM;
- permissões por role.

### Etapa 2

```text
Oracle DW CNARH40 -> tb_mv_sfi_cnarh40
```

Características:

- opcional;
- requer `oracledb`;
- usuário padrão `DW_RO`;
- senha solicitada a cada execução;
- senha descartada após uso;
- carga em lote para PostgreSQL.

### Segurança

O ETL web é restrito à role de client `edicao` por meio de `auth.can_write` e usa a conta técnica PostgreSQL `durh_web_rw` para executar no banco. O usuário legado `telemetria_rw` permanece somente para QGIS/standalone. A operação exige confirmação antes de apagar/reconstruir tabelas.

---

## 13. Banco de Dados

### Conexão

Arquivo: `components/db.py`

```python
psycopg2.connect(
    host=...,
    port=...,
    dbname=...,
    user=st.secrets["PG_WEB_RO_USER"],
    password=st.secrets["PG_WEB_RO_PASSWORD"],
)
```

`run_query()` sempre espera `params` como tupla:

```python
run_query(SQL, (valor,))
```

Nunca passar string direta como parâmetro.

### Objetos principais

| Objeto | Uso |
|---|---|
| `tb_intervencao` | Medidores/intervenções |
| `tb_interferencia` | Interferências/outorgas |
| `tb_intervencao_interferencia` | Vínculo medidor x interferência |
| `tb_codigo_uc_intervencao` | Código UC por intervenção |
| `tb_telemetria_intervencao` | Leituras de 15 minutos |
| `tb_telemetria_intervencao_diaria` | Consumo diário |
| `view_ft_intervencao` | Consulta consolidada de medidores |
| `view_usuario_operador_id_rotulo` | Busca e vínculo operador/usuário/rótulo |
| `view_volume_outorgado` | Volumes mensais outorgados |
| `tb_mapserver_obrigatoriedade` | Cache ETL ArcGIS |
| `tb_mv_sfi_cnarh40` | Cache ETL Oracle DW |
| `tb_auditoria` | Registro de ações sensíveis |

---

## 14. Assets e Identidade Visual

### Header global

O header superior é renderizado por `app.py` e estilizado por `components/theme.py`.

Identidade atual:

- fundo azul escuro `#071D41`;
- logotipo ANA em `assets/ana.png`;
- texto permanente `DURH Diária por Telemetria`;
- versão `1.1.0`;
- badge `DEV` quando em modo desenvolvimento.

### Login

Tela de login atual:

- fundo branco;
- cabeçalho com `assets/cabeca.png`;
- imagem reduzida para aproximadamente 2/3 da largura;
- título `DURH Diária por Telemetria`;
- subtítulo `Sistema de Cadastro e Monitoramento — SFI/ANA`;
- botao **Entrar** centralizado, com navegacao para o Keycloak na mesma aba;
- legenda da Resolucao ANA n. 188/2024 centralizada;
- tela publica sem sidebar nem controle para reabri-lo.

---

## 15. Manutenção

### Alterar versão exibida no header

Editar em `app.py`:

```python
'<span class="durh-header-version">1.1.0</span>'
```

### Alterar conexão de produção

Editar `.streamlit/secrets.toml`:

```toml
PG_HOST = "..."
PG_PORT = 5432
PG_DB   = "..."
```

### Alterar usuário de desenvolvimento

Variável de ambiente para selecionar um usuário autorizado no fluxo Keycloak/OIDC (não é usuário PostgreSQL):

```powershell
$env:DURH_DEV_USER = "usuario@ana.gov.br"
```

### Adicionar nova página

1. Criar arquivo em `pages/`.
2. Declarar `st.Page` em `app.py`.
3. Inserir na seção correta de `st.navigation`.
4. Aplicar `apply_theme()` e `require_auth()`.
5. Usar `require_write()` se for página de escrita/administração.

### Alterar webservices do mapa

Atualizar os trechos correspondentes em `pages/PRINCIPAL/2_Monitoramento.py`, garantindo sincronia entre:

- camada Leaflet;
- legenda;
- tabela;
- busca/identify;
- nomes exibidos no painel.

### Regra de alteração protegida

No workspace interno de origem, `AGENTS.md` e `.codex/` estabelecem os controles de alteração; esses artefatos são intencionalmente excluídos do pacote mínimo. Mantenedores no GitLab devem preservar os seguintes controles de governança:

1. Identificar arquivos afetados.
2. Solicitar aprovação explícita.
3. Criar backup integral.
4. Registrar os backups antes de modificar.
5. Garantir rollback completo quando solicitado.

---

## 16. Troubleshooting

### Como iniciar o Streamlit

```powershell
Set-Location 'D:\caminho\para\durh_web_v11'
.\.venv\Scripts\Activate.ps1
streamlit run app.py
```

### Login não avança no primeiro clique

Verificar:

- cookie `durh_session`;
- bloqueio de cookies no navegador;
- se `render_set_cookie()` está executando recarregamento;
- console do navegador.

### Logout nao retorna corretamente a tela inicial

O comportamento esperado e: encerramento da sessao SSO no Keycloak, retorno para `http://localhost:8501`, limpeza da sessao local e exibicao imediata da tela inicial sem sidebar. Nao deve ser necessario pressionar F5. Verificar o `post_logout_redirect_uri` permitido no client, o relogio da maquina e a configuracao de `OIDC_STATE_SECRET`.

### `ProxyError` ao acessar o Keycloak

Verificar `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` e `NO_PROXY` no processo que iniciou o Streamlit. Um proxy local invalido, como `127.0.0.1:9`, impede a troca do authorization code pelo token. Remova as variaveis indevidas ou inclua `sso.snirh.gov.br` em `NO_PROXY` conforme a politica de rede da ANA; depois reinicie o processo do Streamlit.

### Porta 8501 indisponivel

O redirect cadastrado no Keycloak usa `http://localhost:8501`; portanto, encerre o processo antigo que ocupa a porta antes de iniciar outra instancia. Nao altere a porta sem atualizar tambem as URIs permitidas do client no Keycloak.

### Erro de página não encontrada

Verificar se o caminho passado para `st.Page` existe e se `st.page_link` usa páginas registradas em `st.navigation`.

### Erro de banco ou loop de senha

`check_db_alive()` exibe host, porta, database e detalhe da exceção. Verificar:

- VPN;
- host/porta;
- database;
- usuário/senha;
- perfil PostgreSQL;
- `st.secrets`.

### Caracteres acentuados aparecem corrompidos no terminal

O arquivo pode estar correto em UTF-8, mas o terminal PowerShell pode exibir mojibake dependendo da codepage. Validar pelo navegador ou por leitura Python com UTF-8.

### Mapa não carrega

Verificar:

- conectividade com basemaps;
- VPN;
- scripts Leaflet;
- URLs dos webservices;
- console do navegador;
- se a aba `Mapa` foi selecionada após carregar dados.

### TXT 15 minutos não atualiza data

Validar se:

- `monit.data_sel` foi atualizado ao clicar no dia;
- origem da data (`monit.data_src`) está correta;
- exportação 15 minutos está vinculada ao dia selecionado.

### Conversão de `cv` ou `m³/h` não ocorreu

Na edição de medidores, confirmar:

- valor digitado;
- unidade selecionada;
- confirmação de alteração;
- se a mensagem de conversão apareceu;
- se as unidades voltaram ao default após salvar.

---

## 17. Referências

| Recurso | Link |
|---|---|
| Resolução ANA n. 188/2024 | https://www.gov.br/ana/pt-br/assuntos/regulacao-e-fiscalizacao/automonitoramento |
| Streamlit | https://docs.streamlit.io |
| Plotly | https://plotly.com/python |
| Leaflet | https://leafletjs.com |
| PostgreSQL | https://www.postgresql.org/docs |
| psycopg2 | https://www.psycopg.org/docs |
| ArcGIS REST API | https://developers.arcgis.com/rest/services-reference/enterprise |
| Portal Águas Brasil | https://aguasbrasil.snirh.gov.br |
| ANA | https://www.gov.br/ana |

---

> **Autor:** Equipe COGED/STI/ANA  
> **Última atualização:** Junho/2026  
> **Versão documentada:** DURH Diária por Telemetria — Web 1.1.0

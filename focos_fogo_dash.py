#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
focos_fogo_dash.py

Script único, preparado para uso contínuo e publicação em site, com dois modos:

1) ATUALIZADOR DIÁRIO (cron)
   - baixa os focos mais recentes do Programa Queimadas/INPE;
   - consolida o ano corrente no mesmo padrão histórico;
   - combina histórico + ano corrente;
   - aplica a janela comparável de 01/01 até o dia/mês da atualização;
   - cria de forma ATÔMICA o banco SQLite usado pelo dashboard.

2) DASHBOARD (Streamlit)
   - NÃO faz download durante o acesso dos usuários;
   - lê apenas o snapshot SQLite já pronto;
   - permite análise estadual, municipal, espacial, por bioma e por período;
   - não gera PNG ou PDF;
   - verifica periodicamente a assinatura do snapshot e só recarrega a sessão
     quando um novo banco é publicado pelo cron;
   - usa layout otimizado para incorporação no site do CEMPA, com filtros no topo
     e mapa municipal em posição de destaque.

Essa separação dentro do mesmo arquivo evita que vários visitantes do site
acionem downloads simultâneos. O cron atualiza primeiro os dados; depois o
dashboard passa a ler a nova base sem precisar reiniciar o serviço.

Estrutura esperada:

    projeto/
    ├── focos_fogo_dash.py
    ├── assets/logos/
    └── data/
        ├── historico/   # focos_br_ref_2020.csv/.zip, ...
        ├── cache/       # downloads do ano corrente
        └── dashboard/   # banco SQLite gerado automaticamente

Primeira atualização / atualização manual:

    python focos_fogo_dash.py --update-only --force

Atualização diária para cron:

    python focos_fogo_dash.py --update-only

Reconstruir apenas o banco do dashboard sem internet:

    python focos_fogo_dash.py --snapshot-only

Abrir o dashboard:

    python -m streamlit run focos_fogo_dash.py

Dependências:

    python -m pip install -r requirements.txt
"""

from __future__ import annotations

import argparse
import calendar
import csv
import hashlib
import io
import json
import re
import ssl
import sqlite3
import sys
import time
import unicodedata
import urllib.request
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st


# =============================================================================
# CONFIGURAÇÃO
# =============================================================================

PROJECT_ROOT = Path(__file__).resolve().parent
HISTORICO_DIR = PROJECT_ROOT / "data" / "historico"
CACHE_DIR = PROJECT_ROOT / "data" / "cache"
ANUAL_DIR = CACHE_DIR / "anual"
MENSAL_DIR = CACHE_DIR / "mensal"
DIARIO_DIR = CACHE_DIR / "diario"
BRUTO_MENSAL_DIR = CACHE_DIR / "bruto_mensal"
LIMITES_DIR = CACHE_DIR / "limites"
GEOJSON_PATH = LIMITES_DIR / "go_municipios.geojson"
UPDATE_MARKER = CACHE_DIR / "ultima_atualizacao_dashboard.json"
UPDATE_LOG = CACHE_DIR / "dashboard_update.log"

DASHBOARD_DATA_DIR = PROJECT_ROOT / "data" / "dashboard"
SNAPSHOT_DB = DASHBOARD_DATA_DIR / "focos_fogo_dash.sqlite"
SNAPSHOT_META = DASHBOARD_DATA_DIR / "snapshot_meta.json"
AUTO_REFRESH_SECONDS = 600

LOGO_1 = PROJECT_ROOT / "assets" / "logos" / "logo_1.png"
LOGO_2 = PROJECT_ROOT / "assets" / "logos" / "logo_2.png"

URL_MENSAL = (
    "https://dataserver-coids.inpe.br/queimadas/queimadas/"
    "focos/csv/mensal/Brasil"
)
URL_DIARIO = (
    "https://dataserver-coids.inpe.br/queimadas/queimadas/"
    "focos/csv/diario/Brasil"
)
URL_GEOJSON_GO = (
    "https://raw.githubusercontent.com/tbrugz/geodata-br/master/"
    "geojson/geojs-52-mun.json"
)

SATELITE_REFERENCIA = "AQUA_M-T"
ESTADO_ANALISE = "GOIAS"
ANO_INICIAL = 2020
CHUNKSIZE = 200_000
N_TENTATIVAS = 4
ESPERA_ENTRE_TENTATIVAS_S = 15
TOP_RANKING = 20

COLUNAS_PADRAO = [
    "id_bdq", "foco_id", "lat", "lon", "data_pas",
    "pais", "estado", "municipio", "bioma",
]

MESES_PT = {
    1: "Jan", 2: "Fev", 3: "Mar", 4: "Abr", 5: "Mai", 6: "Jun",
    7: "Jul", 8: "Ago", 9: "Set", 10: "Out", 11: "Nov", 12: "Dez",
}

COR_ATUAL = "#D55E00"
COR_HIST = "#4C78A8"
COR_MEDIA = "#555555"


# =============================================================================
# UTILITÁRIOS
# =============================================================================

def criar_diretorios() -> None:
    for p in (
        HISTORICO_DIR, CACHE_DIR, ANUAL_DIR, MENSAL_DIR,
        DIARIO_DIR, BRUTO_MENSAL_DIR, LIMITES_DIR, DASHBOARD_DATA_DIR,
    ):
        p.mkdir(parents=True, exist_ok=True)


def agora_local() -> pd.Timestamp:
    return pd.Timestamp.now().normalize()


def agora_gmt() -> datetime:
    return datetime.now(timezone.utc)


def hoje_gmt_zerado() -> datetime:
    return agora_gmt().replace(hour=0, minute=0, second=0, microsecond=0)


def registrar_log(mensagem: str) -> None:
    criar_diretorios()
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    linha = f"{timestamp} | {mensagem}"
    print(linha, flush=True)
    try:
        with UPDATE_LOG.open("a", encoding="utf-8") as f:
            f.write(linha + "\n")
    except OSError:
        pass


def normalizar_nome(valor: object) -> str:
    if pd.isna(valor):
        return ""
    texto = str(valor).strip().upper()
    texto = unicodedata.normalize("NFD", texto)
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    texto = re.sub(r"[^A-Z0-9 ]", " ", texto)
    return re.sub(r"\s+", " ", texto).strip()


def titulo_municipio(valor: str) -> str:
    palavras = str(valor).strip().title().split()
    conectores = {"Da", "Das", "De", "Do", "Dos", "E"}
    return " ".join(
        p.lower() if i > 0 and p in conectores else p
        for i, p in enumerate(palavras)
    )


def fmt_int(valor: float | int | None) -> str:
    if valor is None or pd.isna(valor):
        return "—"
    return f"{int(round(float(valor))):,}".replace(",", ".")


def fmt_pct(valor: float | int | None) -> str:
    if valor is None or pd.isna(valor) or not np.isfinite(float(valor)):
        return "—"
    return f"{float(valor):+.1f}%".replace(".", ",")


def coluna_existente(df: pd.DataFrame, candidatos: list[str]) -> str | None:
    for coluna in candidatos:
        if coluna in df.columns:
            return coluna
    return None


def decodificar_bytes(bruto: bytes) -> str:
    try:
        return bruto.decode("utf-8")
    except UnicodeDecodeError:
        return bruto.decode("latin-1")


def request_bytes(url: str, timeout: int = 300) -> bytes:
    req = Request(url, headers={"User-Agent": "focos-fogo-dash/1.0"})
    with urlopen(req, timeout=timeout) as resposta:
        return resposta.read()


def request_texto(url: str, timeout: int = 300) -> str:
    return decodificar_bytes(request_bytes(url, timeout=timeout))


def baixar_com_tentativas(url: str, destino: Path, sobrescrever: bool = False) -> bool:
    destino.parent.mkdir(parents=True, exist_ok=True)
    if destino.exists() and destino.stat().st_size > 0 and not sobrescrever:
        return True

    temporario = destino.with_suffix(destino.suffix + ".tmp")
    ultimo_erro: Exception | None = None

    for tentativa in range(1, N_TENTATIVAS + 1):
        try:
            registrar_log(f"Baixando {url}")
            bruto = request_bytes(url, timeout=600)
            temporario.write_bytes(bruto)
            temporario.replace(destino)
            registrar_log(
                f"Salvo {destino.name} ({destino.stat().st_size / 1024 / 1024:.2f} MB)"
            )
            return True
        except HTTPError as erro:
            if erro.code == 404:
                registrar_log(f"Arquivo ainda não disponível: {url}")
                return False
            ultimo_erro = erro
        except (URLError, TimeoutError, OSError) as erro:
            ultimo_erro = erro

        registrar_log(
            f"Tentativa {tentativa}/{N_TENTATIVAS} falhou: {ultimo_erro}"
        )
        if tentativa < N_TENTATIVAS:
            time.sleep(ESPERA_ENTRE_TENTATIVAS_S)

    raise RuntimeError(f"Não foi possível baixar {url}: {ultimo_erro}")


def hash_inteiro_estavel(valor: str) -> int:
    digest = hashlib.sha1(valor.encode("utf-8")).hexdigest()[:15]
    return int(digest, 16)


def foco_id_estavel(df: pd.DataFrame) -> pd.Series:
    base = (
        df["data_pas"].astype(str)
        + "|" + df["lat"].round(5).astype(str)
        + "|" + df["lon"].round(5).astype(str)
        + "|" + df["estado"].astype(str)
        + "|" + df["municipio"].astype(str)
    )
    return base.map(lambda v: str(uuid.uuid5(uuid.NAMESPACE_URL, v)))


# =============================================================================
# PADRONIZAÇÃO DOS DADOS
# =============================================================================

def validar_colunas_padrao(df: pd.DataFrame, origem: Path | str) -> None:
    faltantes = [c for c in COLUNAS_PADRAO if c not in df.columns]
    if faltantes:
        raise ValueError(
            f"{origem}: colunas ausentes: {', '.join(faltantes)}. "
            f"Esperado: {', '.join(COLUNAS_PADRAO)}"
        )


def padronizar_focos_referencia(
    df: pd.DataFrame,
    origem: Path | str,
    filtrar_satelite: bool,
) -> pd.DataFrame:
    dados = df.copy()
    dados.columns = [str(c).strip() for c in dados.columns]

    if not filtrar_satelite:
        validar_colunas_padrao(dados, origem)
        saida = dados[COLUNAS_PADRAO].copy()
    else:
        col_sat = coluna_existente(
            dados, ["satelite", "Satelite", "satélite", "Satélite"]
        )
        if col_sat is None:
            raise ValueError(f"{origem}: coluna de satélite não encontrada")

        dados = dados[
            dados[col_sat].astype(str).str.strip().str.upper()
            .eq(SATELITE_REFERENCIA.upper())
        ].copy()
        if dados.empty:
            return pd.DataFrame(columns=COLUNAS_PADRAO)

        candidatos = {
            "id_bdq": ["id_bdq", "ID_BDQ", "id", "ID"],
            "foco_id": ["foco_id", "FocoId"],
            "lat": ["lat", "latitude", "Latitude", "LATITUDE"],
            "lon": ["lon", "longitude", "Longitude", "LONGITUDE"],
            "data_pas": ["data_pas", "data_hora_gmt", "data_hora", "DataHora", "data"],
            "pais": ["pais", "Pais", "país", "País"],
            "estado": ["estado", "Estado", "uf", "UF"],
            "municipio": ["municipio", "Municipio", "município", "Município"],
            "bioma": ["bioma", "Bioma"],
        }
        enc = {nome: coluna_existente(dados, ops) for nome, ops in candidatos.items()}
        obrigatorias = ["lat", "lon", "data_pas", "estado", "municipio", "bioma"]
        faltantes = [nome for nome in obrigatorias if enc[nome] is None]
        if faltantes:
            raise ValueError(
                f"{origem}: campos necessários ausentes: {', '.join(faltantes)}"
            )

        saida = pd.DataFrame(index=dados.index)
        saida["lat"] = pd.to_numeric(dados[enc["lat"]], errors="coerce")
        saida["lon"] = pd.to_numeric(dados[enc["lon"]], errors="coerce")
        saida["data_pas"] = pd.to_datetime(
            dados[enc["data_pas"]], errors="coerce"
        ).dt.strftime("%Y-%m-%d %H:%M:%S")
        saida["pais"] = (
            dados[enc["pais"]].astype(str).str.strip()
            if enc["pais"] is not None else "Brasil"
        )
        saida["estado"] = dados[enc["estado"]].astype(str).str.strip()
        saida["municipio"] = dados[enc["municipio"]].astype(str).str.strip()
        saida["bioma"] = dados[enc["bioma"]].astype(str).str.strip()

        if enc["foco_id"] is not None:
            foco = dados[enc["foco_id"]].astype(str).str.strip()
            foco = foco.mask(foco.isin({"", "nan", "None", "<NA>"}))
            saida["foco_id"] = foco
        else:
            saida["foco_id"] = pd.NA

        aus_foco = saida["foco_id"].isna()
        if aus_foco.any():
            saida.loc[aus_foco, "foco_id"] = foco_id_estavel(saida.loc[aus_foco])

        if enc["id_bdq"] is not None:
            saida["id_bdq"] = pd.to_numeric(dados[enc["id_bdq"]], errors="coerce")
        else:
            saida["id_bdq"] = pd.NA

        aus_bdq = saida["id_bdq"].isna()
        if aus_bdq.any():
            saida.loc[aus_bdq, "id_bdq"] = saida.loc[
                aus_bdq, "foco_id"
            ].map(hash_inteiro_estavel)

        saida = saida[COLUNAS_PADRAO]

    saida["id_bdq"] = pd.to_numeric(saida["id_bdq"], errors="coerce").astype("Int64")
    saida["foco_id"] = saida["foco_id"].astype("string").str.strip()
    saida["lat"] = pd.to_numeric(saida["lat"], errors="coerce")
    saida["lon"] = pd.to_numeric(saida["lon"], errors="coerce")
    datas = pd.to_datetime(saida["data_pas"], errors="coerce")
    saida["data_pas"] = datas.dt.strftime("%Y-%m-%d %H:%M:%S")

    for c in ["pais", "estado", "municipio", "bioma"]:
        saida[c] = saida[c].astype("string").str.strip()

    saida = saida.dropna(subset=COLUNAS_PADRAO).copy()
    saida = saida[
        saida["foco_id"].ne("")
        & saida["estado"].ne("")
        & saida["municipio"].ne("")
    ].copy()
    saida = saida.drop_duplicates(subset=["foco_id"], keep="last")
    return saida.sort_values("data_pas").reset_index(drop=True)[COLUNAS_PADRAO]


def ler_csv_ou_zip(caminho: Path, filtrar_satelite: bool) -> pd.DataFrame:
    """Lê CSV ou ZIP contendo um CSV, em chunks quando possível."""
    partes: list[pd.DataFrame] = []

    if caminho.suffix.lower() == ".zip":
        with zipfile.ZipFile(caminho) as z:
            csvs = [n for n in z.namelist() if n.lower().endswith(".csv")]
            if not csvs:
                raise ValueError(f"{caminho}: ZIP sem CSV")
            nome_csv = csvs[0]
            with z.open(nome_csv) as f:
                texto = io.TextIOWrapper(f, encoding="utf-8", errors="replace")
                reader = pd.read_csv(texto, chunksize=CHUNKSIZE, low_memory=False)
                for chunk in reader:
                    p = padronizar_focos_referencia(chunk, caminho, filtrar_satelite)
                    if not p.empty:
                        partes.append(p)
    else:
        reader = pd.read_csv(
            caminho,
            chunksize=CHUNKSIZE,
            encoding="utf-8",
            encoding_errors="replace",
            low_memory=False,
        )
        for chunk in reader:
            p = padronizar_focos_referencia(chunk, caminho, filtrar_satelite)
            if not p.empty:
                partes.append(p)

    if not partes:
        return pd.DataFrame(columns=COLUNAS_PADRAO)

    return padronizar_focos_referencia(
        pd.concat(partes, ignore_index=True), caminho, filtrar_satelite=False
    )


def carregar_texto_inpe(texto_csv: str, origem: str) -> pd.DataFrame:
    bruto = pd.read_csv(io.StringIO(texto_csv), low_memory=False)
    return padronizar_focos_referencia(bruto, origem, filtrar_satelite=True)


# =============================================================================
# DOWNLOAD/ATUALIZAÇÃO DO ANO CORRENTE
# =============================================================================

def listar_mensais_disponiveis(ano: int) -> list[tuple[int, str]]:
    html = request_texto(URL_MENSAL + "/", timeout=300)
    padrao = re.compile(rf"focos_mensal_br_({ano}\d{{2}})\.(csv|zip)")
    encontrados: dict[int, str] = {}
    for yyyymm, ext in padrao.findall(html):
        encontrados[int(yyyymm[-2:])] = ext.lower()
    return sorted(encontrados.items())


def processar_mes_atual(ano: int, mes: int, extensao: str, mes_corrente: int) -> pd.DataFrame:
    yyyymm = f"{ano}{mes:02d}"
    nome = f"focos_mensal_br_{yyyymm}.{extensao}"
    bruto = BRUTO_MENSAL_DIR / nome
    ok = baixar_com_tentativas(
        f"{URL_MENSAL}/{nome}",
        bruto,
        sobrescrever=(mes == mes_corrente),
    )
    if not ok:
        return pd.DataFrame(columns=COLUNAS_PADRAO)

    focos = ler_csv_ou_zip(bruto, filtrar_satelite=True)
    saida = MENSAL_DIR / f"focos_br_ref_{yyyymm}.csv"
    focos.to_csv(saida, index=False, encoding="utf-8", quoting=csv.QUOTE_MINIMAL)
    registrar_log(f"Mês {yyyymm}: {len(focos)} focos AQUA_M-T no Brasil")
    return focos


def baixar_csv_diario(data: datetime) -> str | None:
    url = f"{URL_DIARIO}/focos_diario_br_{data:%Y%m%d}.csv"
    ultimo_erro: Exception | None = None
    for tentativa in range(1, N_TENTATIVAS + 1):
        try:
            return request_texto(url, timeout=300)
        except HTTPError as erro:
            if erro.code == 404:
                registrar_log(f"Arquivo diário ainda não disponível: {url}")
                return None
            ultimo_erro = erro
        except (URLError, TimeoutError) as erro:
            ultimo_erro = erro

        registrar_log(
            f"Tentativa diária {tentativa}/{N_TENTATIVAS} falhou: {ultimo_erro}"
        )
        if tentativa < N_TENTATIVAS:
            time.sleep(ESPERA_ENTRE_TENTATIVAS_S)
    raise RuntimeError(f"Falha no diário {url}: {ultimo_erro}")


def processar_dia_atual() -> pd.DataFrame:
    hoje = hoje_gmt_zerado()
    texto = baixar_csv_diario(hoje)
    if texto is None:
        return pd.DataFrame(columns=COLUNAS_PADRAO)
    focos = carregar_texto_inpe(texto, f"diário {hoje:%Y-%m-%d}")
    saida = DIARIO_DIR / f"focos_br_ref_{hoje:%Y%m%d}.csv"
    focos.to_csv(saida, index=False, encoding="utf-8", quoting=csv.QUOTE_MINIMAL)
    registrar_log(f"Dia {hoje:%Y-%m-%d}: {len(focos)} focos AQUA_M-T no Brasil")
    return focos


def arquivo_anual(ano: int) -> Path:
    return ANUAL_DIR / f"focos_br_ref_{ano}.csv"


def salvar_marker(status: str, mensagem: str, ano: int, n_registros: int | None = None) -> None:
    criar_diretorios()
    payload = {
        "data_local": str(agora_local().date()),
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "status": status,
        "mensagem": mensagem,
        "ano": ano,
        "n_registros_brasil": n_registros,
    }
    UPDATE_MARKER.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def ler_marker() -> dict:
    if not UPDATE_MARKER.exists():
        return {}
    try:
        return json.loads(UPDATE_MARKER.read_text(encoding="utf-8"))
    except Exception:
        return {}


def precisa_atualizar(force: bool = False) -> bool:
    if force:
        return True
    hoje = agora_local()
    atual = arquivo_anual(int(hoje.year))
    if not atual.exists() or atual.stat().st_size == 0:
        return True
    if not SNAPSHOT_DB.exists() or SNAPSHOT_DB.stat().st_size == 0:
        return True
    marker = ler_marker()
    return marker.get("data_local") != str(hoje.date()) or marker.get("status") != "ok"


def atualizar_ano_corrente(force: bool = False) -> Path:
    criar_diretorios()
    hoje = agora_local()
    ano = int(hoje.year)
    destino = arquivo_anual(ano)

    if not precisa_atualizar(force=force):
        registrar_log(f"Dados de {ano} já atualizados hoje; mantendo cache anual")
        return destino

    registrar_log(f"Iniciando atualização diária do ano {ano}")
    mensais = listar_mensais_disponiveis(ano)
    if not mensais:
        raise RuntimeError(f"Nenhum arquivo mensal encontrado para {ano}")

    partes: list[pd.DataFrame] = []
    for mes, ext in mensais:
        try:
            parte = processar_mes_atual(ano, mes, ext, int(hoje.month))
            if not parte.empty:
                partes.append(parte)
        except Exception as erro:
            registrar_log(f"Erro no mês {mes:02d}: {erro}")

    if not partes:
        raise RuntimeError("Nenhum arquivo mensal foi processado")

    anual = pd.concat(partes, ignore_index=True)

    try:
        diario = processar_dia_atual()
        if not diario.empty:
            anual = pd.concat([anual, diario], ignore_index=True)
    except Exception as erro:
        registrar_log(f"Falha no arquivo diário; seguindo com mensais: {erro}")

    anual = padronizar_focos_referencia(
        anual, "consolidação anual", filtrar_satelite=False
    )

    # Salva de forma atômica para evitar arquivo parcial durante leitura do dashboard.
    temp = destino.with_suffix(".csv.tmp")
    anual.to_csv(temp, index=False, encoding="utf-8", quoting=csv.QUOTE_MINIMAL)
    temp.replace(destino)

    registrar_log(f"Download/consolidação concluído: {destino} | {len(anual)} registros Brasil")
    return destino


def garantir_atualizacao_diaria(force: bool = False) -> tuple[bool, str]:
    """Baixa/consolida os dados e só então publica o snapshot do dashboard."""
    ano = int(agora_local().year)
    atual = arquivo_anual(ano)

    if not precisa_atualizar(force=force):
        return True, "Dados e snapshot do dashboard já estão atualizados hoje."

    try:
        atualizar_ano_corrente(force=force)
        info = construir_snapshot_dashboard(data_corte=agora_local())
        salvar_marker(
            "ok",
            "Download e snapshot do dashboard concluídos",
            ano=ano,
            n_registros=info.get("n_focos_go"),
        )
        return True, (
            f"Atualização concluída: {info.get('n_focos_go', 0)} focos de Goiás "
            f"na janela comparável; snapshot publicado."
        )
    except Exception as erro:
        registrar_log(f"ERRO na atualização: {erro}")
        if SNAPSHOT_DB.exists() and SNAPSHOT_DB.stat().st_size > 0:
            salvar_marker("erro", str(erro), ano=ano)
            return False, f"Falha na atualização; dashboard mantém o snapshot anterior. Erro: {erro}"
        if atual.exists() and atual.stat().st_size > 0:
            salvar_marker("erro", str(erro), ano=ano)
        raise


# =============================================================================
# HISTÓRICO E JANELA COMPARÁVEL
# =============================================================================

def ano_do_nome(caminho: Path) -> int | None:
    m = re.search(r"focos_br_ref_(\d{4})(?:\D|$)", caminho.name)
    return int(m.group(1)) if m else None


def descobrir_arquivos() -> list[Path]:
    criar_diretorios()
    candidatos: list[Path] = []
    for ext in ("csv", "zip"):
        candidatos.extend(HISTORICO_DIR.rglob(f"focos_br_ref_*.{ext}"))

    ano_atual = int(agora_local().year)
    atual = arquivo_anual(ano_atual)
    if atual.exists():
        candidatos.append(atual)

    # Um arquivo por ano; cache do ano corrente tem prioridade.
    por_ano: dict[int, Path] = {}
    for p in sorted(candidatos):
        ano = ano_do_nome(p)
        if ano is None or ano < ANO_INICIAL or ano > ano_atual:
            continue
        if ano == ano_atual and p.resolve() == atual.resolve():
            por_ano[ano] = p
        elif ano not in por_ano:
            por_ano[ano] = p
    return [por_ano[a] for a in sorted(por_ano)]


def carregar_base_historica() -> tuple[pd.DataFrame, list[int]]:
    arquivos = descobrir_arquivos()
    if not arquivos:
        raise FileNotFoundError(
            f"Nenhum focos_br_ref_AAAA.csv/.zip encontrado em {HISTORICO_DIR}"
        )

    partes: list[pd.DataFrame] = []
    anos_encontrados: list[int] = []

    for caminho in arquivos:
        ano = ano_do_nome(caminho)
        if ano is None:
            continue
        focos = ler_csv_ou_zip(caminho, filtrar_satelite=False)
        if focos.empty:
            continue
        focos["data"] = pd.to_datetime(focos["data_pas"], errors="coerce")
        focos = focos.dropna(subset=["data"]).copy()
        focos["ano"] = focos["data"].dt.year.astype(int)
        focos["estado_key"] = focos["estado"].map(normalizar_nome)
        focos["municipio_key"] = focos["municipio"].map(normalizar_nome)
        focos = focos[
            focos["estado_key"].eq(ESTADO_ANALISE)
            & focos["municipio_key"].ne("")
            & focos["ano"].eq(ano)
        ].copy()
        focos["municipio"] = focos["municipio_key"]
        if not focos.empty:
            partes.append(focos)
            anos_encontrados.append(ano)

    if not partes:
        raise RuntimeError("Os arquivos foram lidos, mas nenhum foco de Goiás foi encontrado")

    base = pd.concat(partes, ignore_index=True)
    base = base.drop_duplicates(subset=["foco_id"], keep="last")
    base = base.sort_values("data").reset_index(drop=True)
    return base, sorted(set(anos_encontrados))


def data_equivalente(ano: int, referencia: pd.Timestamp) -> pd.Timestamp:
    ultimo_dia = calendar.monthrange(ano, referencia.month)[1]
    dia = min(referencia.day, ultimo_dia)
    return pd.Timestamp(year=ano, month=referencia.month, day=dia)


def preparar_base_comparavel(
    base: pd.DataFrame,
    anos: list[int],
    data_corte: pd.Timestamp,
) -> pd.DataFrame:
    partes: list[pd.DataFrame] = []
    for ano in anos:
        inicio = pd.Timestamp(year=ano, month=1, day=1)
        fim = data_equivalente(ano, data_corte)
        fim_inc = fim + pd.Timedelta(days=1) - pd.Timedelta(microseconds=1)
        rec = base[
            (base["ano"] == ano)
            & (base["data"] >= inicio)
            & (base["data"] <= fim_inc)
        ].copy()
        if rec.empty:
            continue
        rec["mes"] = rec["data"].dt.month.astype(int)
        dias = (rec["data"].dt.normalize() - inicio).dt.days
        rec["semana_janela"] = (dias // 7 + 1).astype(int)
        partes.append(rec)

    if not partes:
        return pd.DataFrame(columns=list(base.columns) + ["mes", "semana_janela"])
    return pd.concat(partes, ignore_index=True)


# =============================================================================
# SNAPSHOT ATÔMICO DO DASHBOARD
# =============================================================================

def _escrever_sqlite_atomico(base_comp: pd.DataFrame, anos: list[int], data_corte: pd.Timestamp) -> dict:
    """Cria um SQLite temporário e publica com rename atômico ao final."""
    criar_diretorios()
    temp = SNAPSHOT_DB.with_suffix(".sqlite.tmp")
    if temp.exists():
        temp.unlink()

    focos = base_comp[[
        "foco_id", "data", "ano", "municipio", "lat", "lon",
        "bioma", "mes", "semana_janela",
    ]].copy()
    focos["data"] = pd.to_datetime(focos["data"], errors="coerce").dt.strftime("%Y-%m-%d %H:%M:%S")

    municipal = (
        base_comp.groupby(["municipio", "ano"]).size().rename("n_focos").reset_index()
        if not base_comp.empty else pd.DataFrame(columns=["municipio", "ano", "n_focos"])
    )
    estadual = (
        base_comp.groupby("ano").size().rename("n_focos").reset_index()
        if not base_comp.empty else pd.DataFrame(columns=["ano", "n_focos"])
    )
    biomas = (
        base_comp.groupby(["ano", "bioma"]).size().rename("n_focos").reset_index()
        if not base_comp.empty else pd.DataFrame(columns=["ano", "bioma", "n_focos"])
    )

    meta = {
        "schema_version": "3",
        "data_corte": str(pd.Timestamp(data_corte).date()),
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
        "ano_inicial": str(min(anos) if anos else ANO_INICIAL),
        "ano_final": str(max(anos) if anos else int(pd.Timestamp(data_corte).year)),
        "anos": ",".join(str(a) for a in anos),
        "satelite": SATELITE_REFERENCIA,
        "estado": ESTADO_ANALISE,
        "n_focos_go": str(len(focos)),
    }

    conn = sqlite3.connect(str(temp))
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        focos.to_sql("focos", conn, index=False, if_exists="replace")
        municipal.to_sql("municipios_ano", conn, index=False, if_exists="replace")
        estadual.to_sql("estado_ano", conn, index=False, if_exists="replace")
        biomas.to_sql("biomas_ano", conn, index=False, if_exists="replace")
        pd.DataFrame(list(meta.items()), columns=["chave", "valor"]).to_sql(
            "metadata", conn, index=False, if_exists="replace"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_focos_ano ON focos(ano)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_focos_municipio ON focos(municipio)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_focos_ano_municipio ON focos(ano, municipio)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_focos_bioma ON focos(bioma)")
        conn.commit()
    finally:
        conn.close()

    # Só troca o banco visível depois de todo o processamento terminar.
    temp.replace(SNAPSHOT_DB)

    meta_tmp = SNAPSHOT_META.with_suffix(".json.tmp")
    meta_tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    meta_tmp.replace(SNAPSHOT_META)
    return {**meta, "n_focos_go": len(focos)}


def construir_snapshot_dashboard(data_corte: pd.Timestamp | None = None) -> dict:
    """Reconstrói a base pronta para consumo do dashboard, sem gerar figuras."""
    data_corte = pd.Timestamp(data_corte if data_corte is not None else agora_local()).normalize()
    registrar_log("Construindo snapshot do dashboard...")
    base, anos = carregar_base_historica()
    base_comp = preparar_base_comparavel(base, anos, data_corte)
    # Baixa/valida o limite municipal durante a atualização, nunca no acesso público.
    carregar_geojson_go()
    info = _escrever_sqlite_atomico(base_comp, anos, data_corte)
    registrar_log(
        f"Snapshot publicado: {SNAPSHOT_DB} | {info['n_focos_go']} focos de Goiás | "
        f"janela 01/01–{data_corte:%d/%m}"
    )
    return info


def ler_snapshot_meta() -> dict:
    if SNAPSHOT_META.exists():
        try:
            return json.loads(SNAPSHOT_META.read_text(encoding="utf-8"))
        except Exception:
            pass
    if not SNAPSHOT_DB.exists():
        return {}
    try:
        uri = f"file:{SNAPSHOT_DB}?mode=ro"
        with sqlite3.connect(uri, uri=True) as conn:
            tab = pd.read_sql_query("SELECT chave, valor FROM metadata", conn)
        return dict(zip(tab["chave"], tab["valor"]))
    except Exception:
        return {}


# =============================================================================
# GEOJSON E AGREGAÇÕES
# =============================================================================

def carregar_geojson_go() -> dict | None:
    criar_diretorios()
    if not GEOJSON_PATH.exists():
        try:
            req = urllib.request.Request(
                URL_GEOJSON_GO,
                headers={"User-Agent": "focos-fogo-dash/1.0"},
            )
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    GEOJSON_PATH.write_bytes(resp.read())
            except Exception:
                # fallback para ambientes com cadeia SSL incompleta
                contexto = ssl.create_default_context()
                contexto.check_hostname = False
                contexto.verify_mode = ssl.CERT_NONE
                with urllib.request.urlopen(req, context=contexto, timeout=60) as resp:
                    GEOJSON_PATH.write_bytes(resp.read())
        except Exception as erro:
            registrar_log(f"Não foi possível baixar GeoJSON: {erro}")
            return None

    try:
        geo = json.loads(GEOJSON_PATH.read_text(encoding="utf-8"))
        for feat in geo.get("features", []):
            props = feat.setdefault("properties", {})
            nome = props.get("name") or props.get("nome") or props.get("NM_MUN") or ""
            props["nome_original"] = str(nome)
            props["nome_key"] = normalizar_nome(nome)
        return geo
    except Exception as erro:
        registrar_log(f"Erro lendo GeoJSON: {erro}")
        return None


def nomes_municipios_geojson(geo: dict | None) -> pd.DataFrame:
    if not geo:
        return pd.DataFrame(columns=["municipio", "nome_original"])
    linhas = []
    for feat in geo.get("features", []):
        p = feat.get("properties", {})
        if p.get("nome_key"):
            linhas.append({
                "municipio": p["nome_key"],
                "nome_original": p.get("nome_original") or titulo_municipio(p["nome_key"]),
            })
    return pd.DataFrame(linhas).drop_duplicates("municipio")


def resumo_municipal(
    base_comp: pd.DataFrame,
    anos: list[int],
    geo: dict | None,
) -> pd.DataFrame:
    cont = (
        base_comp.groupby(["municipio", "ano"])
        .size()
        .rename("n_focos")
        .reset_index()
    ) if not base_comp.empty else pd.DataFrame(columns=["municipio", "ano", "n_focos"])

    pivot = cont.pivot(index="municipio", columns="ano", values="n_focos")
    pivot = pivot.reindex(columns=anos, fill_value=0).fillna(0).astype(int)
    pivot.columns = [f"focos_{a}" for a in anos]
    pivot = pivot.reset_index()

    base_mun = nomes_municipios_geojson(geo)
    if base_mun.empty:
        base_mun = pd.DataFrame({"municipio": sorted(base_comp["municipio"].unique())})
        base_mun["nome_original"] = base_mun["municipio"].map(titulo_municipio)

    wide = base_mun.merge(pivot, on="municipio", how="left")
    for ano in anos:
        c = f"focos_{ano}"
        if c not in wide.columns:
            wide[c] = 0
        wide[c] = wide[c].fillna(0).astype(int)
    return wide


def adicionar_metricas_historicas(wide: pd.DataFrame, anos: list[int], ano_ref: int) -> pd.DataFrame:
    out = wide.copy()
    hist = [a for a in anos if a < ano_ref]
    col_ref = f"focos_{ano_ref}"
    if col_ref not in out.columns:
        out[col_ref] = 0

    if hist:
        cols = [f"focos_{a}" for a in hist]
        out["media_historica"] = out[cols].mean(axis=1)
        out["maximo_historico"] = out[cols].max(axis=1)
    else:
        out["media_historica"] = np.nan
        out["maximo_historico"] = np.nan

    out["variacao_vs_media_pct"] = np.where(
        out["media_historica"] > 0,
        (out[col_ref] - out["media_historica"]) / out["media_historica"] * 100,
        np.nan,
    )
    return out


def totais_estado(base_comp: pd.DataFrame, anos: list[int]) -> pd.DataFrame:
    if base_comp.empty:
        return pd.DataFrame({"ano": anos, "n_focos": 0})
    s = base_comp.groupby("ano").size().reindex(anos, fill_value=0)
    return s.rename("n_focos").reset_index()


def mensal_estado(base_comp: pd.DataFrame, anos: list[int], mes_final: int) -> pd.DataFrame:
    idx = pd.MultiIndex.from_product(
        [anos, range(1, mes_final + 1)], names=["ano", "mes"]
    )
    if base_comp.empty:
        s = pd.Series(0, index=idx, name="n_focos")
    else:
        s = base_comp.groupby(["ano", "mes"]).size().reindex(idx, fill_value=0)
        s.name = "n_focos"
    df = s.reset_index()
    df["mês"] = df["mes"].map(MESES_PT)
    return df


def semanal_estado(base_comp: pd.DataFrame, anos: list[int], max_semana: int) -> pd.DataFrame:
    idx = pd.MultiIndex.from_product(
        [anos, range(1, max_semana + 1)], names=["ano", "semana_janela"]
    )
    if base_comp.empty:
        s = pd.Series(0, index=idx, name="n_focos")
    else:
        s = base_comp.groupby(["ano", "semana_janela"]).size().reindex(idx, fill_value=0)
        s.name = "n_focos"
    return s.reset_index()


def configurar_figura(fig: go.Figure, altura: int = 430, legenda: bool = True) -> go.Figure:
    fig.update_layout(
        template="plotly_white",
        height=altura,
        margin=dict(l=15, r=15, t=55, b=90 if legenda else 35),
        font=dict(family="Arial, Helvetica, sans-serif", size=13),
        hoverlabel=dict(font_size=13),
    )
    if legenda:
        fig.update_layout(
            legend=dict(
                orientation="h",
                yanchor="top",
                y=-0.20,
                xanchor="center",
                x=0.5,
                title=None,
            )
        )
    return fig


def cores_anos_plotly(anos: list[int], ano_atual: int) -> dict[str, str]:
    # tons históricos discretos + ano atual em laranja
    historicos = [a for a in anos if a != ano_atual]
    azuis = ["#C6DBEF", "#9ECAE1", "#6BAED6", "#4292C6", "#2171B5", "#084594"]
    mapa: dict[str, str] = {}
    for i, ano in enumerate(historicos):
        mapa[str(ano)] = azuis[min(i, len(azuis) - 1)]
    mapa[str(ano_atual)] = COR_ATUAL
    return mapa


# =============================================================================
# CARREGAMENTO PARA STREAMLIT
# =============================================================================

def assinatura_snapshot() -> tuple:
    itens = []
    for p in (SNAPSHOT_DB, SNAPSHOT_META, GEOJSON_PATH):
        if p.exists():
            try:
                itens.append((str(p), p.stat().st_mtime_ns, p.stat().st_size))
            except OSError:
                pass
    return tuple(itens)


@st.cache_data(show_spinner=False)
def carregar_dados_dashboard(assinatura: tuple) -> dict:
    """Lê somente o snapshot pronto; nunca chama o INPE durante acesso público."""
    _ = assinatura
    if not SNAPSHOT_DB.exists() or SNAPSHOT_DB.stat().st_size == 0:
        raise FileNotFoundError(
            "Snapshot do dashboard inexistente. Rode: "
            "python focos_fogo_dash.py --update-only --force"
        )

    uri = f"file:{SNAPSHOT_DB}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        base_comp = pd.read_sql_query("SELECT * FROM focos", conn)
        meta_df = pd.read_sql_query("SELECT chave, valor FROM metadata", conn)

    if not base_comp.empty:
        base_comp["data"] = pd.to_datetime(base_comp["data"], errors="coerce")
        base_comp["ano"] = pd.to_numeric(base_comp["ano"], errors="coerce").astype("Int64")
        base_comp["mes"] = pd.to_numeric(base_comp["mes"], errors="coerce").astype("Int64")
        base_comp["semana_janela"] = pd.to_numeric(
            base_comp["semana_janela"], errors="coerce"
        ).astype("Int64")
        base_comp = base_comp.dropna(subset=["ano", "data"]).copy()
        base_comp["ano"] = base_comp["ano"].astype(int)
        base_comp["mes"] = base_comp["mes"].astype(int)
        base_comp["semana_janela"] = base_comp["semana_janela"].astype(int)

    meta = dict(zip(meta_df["chave"], meta_df["valor"])) if not meta_df.empty else {}
    anos = [int(x) for x in str(meta.get("anos", "")).split(",") if str(x).strip()]
    if not anos and not base_comp.empty:
        anos = sorted(base_comp["ano"].unique().tolist())

    data_corte = pd.Timestamp(meta.get("data_corte", agora_local())).normalize()
    geo = carregar_geojson_go_local()
    wide = resumo_municipal(base_comp, anos, geo)
    return {
        "base_comp": base_comp,
        "anos": anos,
        "data_corte": data_corte,
        "geo": geo,
        "wide": wide,
        "snapshot_meta": meta,
    }


def carregar_geojson_go_local() -> dict | None:
    """Leitura local do limite municipal. Não faz download no caminho público."""
    if not GEOJSON_PATH.exists():
        return None
    try:
        geo = json.loads(GEOJSON_PATH.read_text(encoding="utf-8"))
        for feat in geo.get("features", []):
            props = feat.setdefault("properties", {})
            nome = props.get("name") or props.get("nome") or props.get("NM_MUN") or ""
            props["nome_original"] = str(nome)
            props["nome_key"] = normalizar_nome(nome)
        return geo
    except Exception as erro:
        registrar_log(f"Erro lendo GeoJSON local: {erro}")
        return None


# =============================================================================
# DASHBOARD
# =============================================================================

def modo_embutido() -> bool:
    """Detecta uso em iframe com ?embed=true."""
    try:
        valor = st.query_params.get("embed", "")
        if isinstance(valor, (list, tuple)):
            valor = valor[-1] if valor else ""
        return str(valor).strip().lower() in {"1", "true", "yes", "sim"}
    except Exception:
        return False


def aplicar_css(embutido: bool = False) -> None:
    topo = "0.35rem" if embutido else "1.0rem"
    st.markdown(
        f"""
        <style>
        .block-container {{
            padding-top: {topo};
            padding-bottom: 1.6rem;
            max-width: 1550px;
        }}
        [data-testid="stMetricValue"] {{font-size: 1.9rem;}}
        [data-testid="stMetricLabel"] {{font-weight: 600;}}
        div[data-testid="stPlotlyChart"] {{
            border: 1px solid #eeeeee;
            border-radius: 8px;
            padding: 4px;
            background: #ffffff;
        }}
        .focos-status {{
            border: 1px solid #e9ecef;
            border-radius: 8px;
            padding: 0.55rem 0.75rem;
            margin: 0 0 0.7rem 0;
            background: #fafafa;
            font-size: 0.88rem;
            color: #444444;
        }}
        .focos-section-label {{
            font-size: 0.82rem;
            font-weight: 600;
            color: #555555;
            margin: 0.2rem 0 0.15rem 0;
        }}
        @media (max-width: 700px) {{
            [data-testid="stMetricValue"] {{font-size: 1.55rem;}}
            .block-container {{padding-left: 0.65rem; padding-right: 0.65rem;}}
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def cabecalho(dados: dict, embutido: bool) -> None:
    """Cabeçalho completo fora do site e faixa compacta quando incorporado."""
    meta = dados.get("snapshot_meta", {})
    gerado = str(meta.get("gerado_em", "não informada"))
    data_corte = dados["data_corte"]

    if embutido:
        st.markdown(
            '<div class="focos-status">'
            f'<strong>Última base:</strong> {gerado} &nbsp;•&nbsp; '
            f'<strong>Período comparável:</strong> 01/01–{data_corte:%d/%m} &nbsp;•&nbsp; '
            'Fonte: Programa Queimadas/INPE • AQUA_M-T'
            '</div>',
            unsafe_allow_html=True,
        )
        return

    c1, c2, c3 = st.columns([8.5, 1.1, 1.1], vertical_alignment="center")
    with c1:
        st.title("Monitoramento de Focos de Calor — Goiás")
        st.caption("Programa Queimadas/INPE • AQUA_M-T • atualização diária")
    with c2:
        if LOGO_1.exists():
            st.image(str(LOGO_1), use_container_width=True)
    with c3:
        if LOGO_2.exists():
            st.image(str(LOGO_2), use_container_width=True)
    st.caption(f"Base publicada: {gerado} | Período comparável: 01/01–{data_corte:%d/%m}")


def controles_topo(dados: dict) -> tuple[int, str, str]:
    """Filtros horizontais adequados para incorporação em página institucional."""
    anos = dados["anos"]
    base_comp = dados["base_comp"]
    wide = dados["wide"]

    biomas = ["Todos"]
    if not base_comp.empty:
        biomas += sorted(
            str(x) for x in base_comp["bioma"].dropna().unique() if str(x).strip()
        )
    nomes = wide.sort_values("nome_original")["nome_original"].astype(str).tolist()

    st.markdown('<div class="focos-section-label">Filtros do painel</div>', unsafe_allow_html=True)
    c1, c2, c3, c4 = st.columns([1.0, 1.25, 2.25, 0.8], vertical_alignment="bottom")
    with c1:
        ano = st.selectbox("Ano", options=list(reversed(anos)), index=0)
    with c2:
        bioma = st.selectbox("Bioma", biomas)
    with c3:
        municipio = st.selectbox("Município", ["Todos"] + nomes)
    with c4:
        if st.button("Recarregar", use_container_width=True, help="Relê o snapshot disponível no servidor."):
            st.cache_data.clear()
            st.rerun()

    return int(ano), bioma, municipio

def filtrar_bioma(base: pd.DataFrame, bioma: str) -> pd.DataFrame:
    if bioma == "Todos":
        return base
    return base[base["bioma"].astype(str) == bioma].copy()


def nome_key_por_original(wide: pd.DataFrame, nome_original: str) -> str | None:
    linha = wide[wide["nome_original"].astype(str) == str(nome_original)]
    if linha.empty:
        return None
    return str(linha.iloc[0]["municipio"])


def metricas_estado(base_f: pd.DataFrame, anos: list[int], ano_ref: int) -> tuple[int, float, float, int]:
    atual = int((base_f["ano"] == ano_ref).sum())
    hist = [a for a in anos if a < ano_ref]
    totais_hist = [int((base_f["ano"] == a).sum()) for a in hist]
    media = float(np.mean(totais_hist)) if totais_hist else np.nan
    variacao = (atual - media) / media * 100 if media and media > 0 else np.nan
    municipios_ativos = int(base_f.loc[base_f["ano"] == ano_ref, "municipio"].nunique())
    return atual, media, variacao, municipios_ativos


def criar_figura_mapa_municipal(
    base_f: pd.DataFrame,
    dados: dict,
    ano_ref: int,
    metrica: str = "Focos",
    altura: int = 590,
    titulo: str | None = None,
) -> go.Figure | None:
    """Cria o mapa municipal para reutilização na visão geral e na aba de mapa."""
    geo = dados["geo"]
    if not geo:
        return None

    anos = dados["anos"]
    wide = resumo_municipal(base_f, anos, geo)
    wide = adicionar_metricas_historicas(wide, anos, ano_ref)
    col_ref = f"focos_{ano_ref}"

    if metrica == "Focos":
        coluna = col_ref
        escala = "OrRd"
        centro = None
        rotulo = f"Focos {ano_ref}"
    elif metrica == "Média histórica":
        coluna = "media_historica"
        escala = "Blues"
        centro = None
        rotulo = "Média histórica"
    else:
        coluna = "variacao_vs_media_pct"
        escala = "RdBu_r"
        centro = 0
        rotulo = "Variação (%)"

    fig = px.choropleth(
        wide,
        geojson=geo,
        locations="municipio",
        featureidkey="properties.nome_key",
        color=coluna,
        hover_name="nome_original",
        hover_data={
            "municipio": False,
            col_ref: True,
            "media_historica": ":.1f",
            "variacao_vs_media_pct": ":.1f",
        },
        color_continuous_scale=escala,
        color_continuous_midpoint=centro,
        labels={coluna: rotulo},
        title=titulo if titulo is not None else f"Municípios de Goiás — {rotulo}",
    )
    fig.update_geos(fitbounds="locations", visible=False, projection_type="mercator")
    fig.update_layout(
        template="plotly_white",
        height=altura,
        margin=dict(l=0, r=0, t=48 if titulo else 8, b=0),
        coloraxis_colorbar=dict(title=rotulo, thickness=14),
    )
    return fig


def aba_visao_geral(base_f: pd.DataFrame, dados: dict, ano_ref: int) -> None:
    anos = dados["anos"]
    data_corte = dados["data_corte"]
    ano_atual = max(anos)

    atual, media, variacao, nmun = metricas_estado(base_f, anos, ano_ref)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric(f"Focos em {ano_ref}", fmt_int(atual))
    c2.metric("Média histórica", fmt_int(media))
    c3.metric("Variação vs média", fmt_pct(variacao))
    c4.metric("Municípios com focos", fmt_int(nmun))

    st.caption(f"Período comparado: 01/01–{data_corte:%d/%m} em todos os anos.")

    # O mapa é o elemento central da visão geral para uso no site institucional.
    st.subheader("Distribuição espacial e municípios em destaque")
    col_mapa, col_rank = st.columns([1.65, 1.0])
    with col_mapa:
        fig_mapa = criar_figura_mapa_municipal(
            base_f, dados, ano_ref, metrica="Focos", altura=585,
            titulo=f"Focos por município — {ano_ref}",
        )
        if fig_mapa is None:
            st.info("Mapa municipal indisponível no snapshot atual.")
        else:
            st.plotly_chart(fig_mapa, use_container_width=True, config={"displayModeBar": False})

    with col_rank:
        wide_f = resumo_municipal(base_f, anos, dados["geo"])
        wide_f = adicionar_metricas_historicas(wide_f, anos, ano_ref)
        col_ref = f"focos_{ano_ref}"
        top_n = min(12, len(wide_f))
        ranking = wide_f.nlargest(top_n, col_ref).sort_values(col_ref, ascending=True)
        fig = px.bar(
            ranking,
            x=col_ref,
            y="nome_original",
            orientation="h",
            labels={col_ref: "Número de focos", "nome_original": "Município"},
            title=f"Top {top_n} municípios — {ano_ref}",
            text=col_ref,
        )
        fig.update_traces(marker_color=COR_ATUAL if ano_ref == ano_atual else COR_HIST)
        configurar_figura(fig, altura=585, legenda=False)
        fig.update_layout(margin=dict(l=10, r=10, t=55, b=35))
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

    st.subheader("Evolução temporal")
    col1, col2 = st.columns([1, 1])
    with col1:
        est = totais_estado(base_f, anos)
        est["ano_str"] = est["ano"].astype(str)
        fig = px.bar(
            est,
            x="ano_str",
            y="n_focos",
            color="ano_str",
            color_discrete_map=cores_anos_plotly(anos, ano_atual),
            labels={"ano_str": "Ano", "n_focos": "Número de focos"},
            title="Total de focos por ano",
            text_auto=True,
        )
        fig.update_layout(showlegend=False)
        configurar_figura(fig, legenda=False)
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

    with col2:
        mes_final = int(data_corte.month)
        mensal = mensal_estado(base_f, anos, mes_final)
        mensal["ano_str"] = mensal["ano"].astype(str)
        fig = px.bar(
            mensal,
            x="mês",
            y="n_focos",
            color="ano_str",
            barmode="group",
            color_discrete_map=cores_anos_plotly(anos, ano_atual),
            labels={"mês": "Mês", "n_focos": "Número de focos", "ano_str": "Ano"},
            title="Distribuição mensal",
        )
        configurar_figura(fig, altura=450, legenda=True)
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

def aba_municipio(
    base_f: pd.DataFrame,
    dados: dict,
    ano_ref: int,
    municipio_original: str,
) -> None:
    wide = resumo_municipal(base_f, dados["anos"], dados["geo"])
    anos = dados["anos"]
    data_corte = dados["data_corte"]
    ano_atual = max(anos)

    if municipio_original == "Todos":
        st.info("Selecione um município na barra lateral para abrir a análise municipal.")
        return

    key = nome_key_por_original(wide, municipio_original)
    if not key:
        st.warning("Município não encontrado na base.")
        return

    mun = base_f[base_f["municipio"] == key].copy()
    wide_m = adicionar_metricas_historicas(wide[wide["municipio"] == key], anos, ano_ref)
    row = wide_m.iloc[0]
    col_ref = f"focos_{ano_ref}"
    atual = int(row.get(col_ref, 0))
    media = row.get("media_historica", np.nan)
    variacao = row.get("variacao_vs_media_pct", np.nan)

    ranking = adicionar_metricas_historicas(wide.copy(), anos, ano_ref)
    ranking = ranking.sort_values(col_ref, ascending=False).reset_index(drop=True)
    pos = ranking.index[ranking["municipio"] == key]
    posicao = int(pos[0] + 1) if len(pos) else None

    st.subheader(titulo_municipio(municipio_original))
    c1, c2, c3, c4 = st.columns(4)
    c1.metric(f"Focos em {ano_ref}", fmt_int(atual))
    c2.metric("Média anterior", fmt_int(media))
    c3.metric("Variação", fmt_pct(variacao))
    c4.metric("Posição em Goiás", f"{posicao}º" if posicao else "—")
    st.caption(f"Período comparado: 01/01–{data_corte:%d/%m}.")

    col1, col2 = st.columns(2)
    with col1:
        vals = []
        for a in anos:
            vals.append({"ano": str(a), "n_focos": int(row.get(f"focos_{a}", 0))})
        df = pd.DataFrame(vals)
        fig = px.bar(
            df, x="ano", y="n_focos", color="ano",
            color_discrete_map=cores_anos_plotly(anos, ano_atual),
            labels={"ano": "Ano", "n_focos": "Número de focos"},
            title="Histórico anual",
            text_auto=True,
        )
        fig.update_layout(showlegend=False)
        configurar_figura(fig, legenda=False)
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

    with col2:
        hist = [a for a in anos if a < ano_ref]
        comp = pd.DataFrame({
            "categoria": ["Média histórica", str(ano_ref)],
            "n_focos": [float(media) if pd.notna(media) else 0.0, atual],
        })
        fig = px.bar(
            comp,
            x="categoria",
            y="n_focos",
            labels={"categoria": "", "n_focos": "Número de focos"},
            title=f"{ano_ref} vs média {hist[0] if hist else '—'}–{hist[-1] if hist else '—'}",
            text_auto=".1f",
        )
        fig.update_traces(marker_color=[COR_MEDIA, COR_ATUAL if ano_ref == ano_atual else COR_HIST])
        configurar_figura(fig, legenda=False)
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

    col1, col2 = st.columns(2)
    with col1:
        mes_final = int(data_corte.month)
        idx = pd.MultiIndex.from_product([anos, range(1, mes_final + 1)], names=["ano", "mes"])
        s = mun.groupby(["ano", "mes"]).size().reindex(idx, fill_value=0).rename("n_focos")
        dm = s.reset_index()
        dm["mês"] = dm["mes"].map(MESES_PT)
        dm["ano_str"] = dm["ano"].astype(str)
        fig = px.bar(
            dm, x="mês", y="n_focos", color="ano_str", barmode="group",
            color_discrete_map=cores_anos_plotly(anos, ano_atual),
            labels={"mês": "Mês", "n_focos": "Número de focos", "ano_str": "Ano"},
            title="Focos mensais",
        )
        configurar_figura(fig, legenda=True)
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

    with col2:
        max_sem = int((data_corte - pd.Timestamp(year=data_corte.year, month=1, day=1)).days // 7 + 1)
        idx = pd.MultiIndex.from_product([anos, range(1, max_sem + 1)], names=["ano", "semana_janela"])
        s = mun.groupby(["ano", "semana_janela"]).size().reindex(idx, fill_value=0).rename("n_focos")
        ds = s.reset_index()
        ds["ano_str"] = ds["ano"].astype(str)
        fig = px.bar(
            ds, x="semana_janela", y="n_focos", color="ano_str", barmode="group",
            color_discrete_map=cores_anos_plotly(anos, ano_atual),
            labels={"semana_janela": "Semana do período", "n_focos": "Número de focos", "ano_str": "Ano"},
            title="Focos semanais",
        )
        configurar_figura(fig, legenda=True)
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

    st.subheader("Focos individuais no período")
    detalhe = mun[mun["ano"] == ano_ref][
        ["data", "lat", "lon", "bioma", "foco_id"]
    ].sort_values("data", ascending=False).copy()
    detalhe["data"] = detalhe["data"].dt.strftime("%d/%m/%Y %H:%M")
    st.dataframe(detalhe, use_container_width=True, hide_index=True, height=320)


def aba_mapa(base_f: pd.DataFrame, dados: dict, ano_ref: int) -> None:
    if not dados["geo"]:
        st.warning("GeoJSON municipal indisponível. O restante do dashboard continua funcionando.")
        return

    metrica = st.radio(
        "Variável do mapa",
        ["Focos", "Média histórica", "Variação vs média (%)"],
        horizontal=True,
    )
    fig = criar_figura_mapa_municipal(
        base_f,
        dados,
        ano_ref,
        metrica=metrica,
        altura=730,
        titulo=f"Municípios de Goiás — {metrica}",
    )
    if fig is not None:
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

def aba_biomas(base_f: pd.DataFrame, dados: dict, ano_ref: int) -> None:
    anos = dados["anos"]
    ano_atual = max(anos)
    if base_f.empty:
        st.info("Sem dados para os filtros selecionados.")
        return

    tab = (
        base_f.groupby(["ano", "bioma"]).size().rename("n_focos").reset_index()
    )
    tab["ano_str"] = tab["ano"].astype(str)

    col1, col2 = st.columns(2)
    with col1:
        atual = tab[tab["ano"] == ano_ref].sort_values("n_focos", ascending=False)
        fig = px.bar(
            atual,
            x="bioma",
            y="n_focos",
            labels={"bioma": "Bioma", "n_focos": "Número de focos"},
            title=f"Focos por bioma — {ano_ref}",
            text_auto=True,
        )
        fig.update_traces(marker_color=COR_ATUAL if ano_ref == ano_atual else COR_HIST)
        configurar_figura(fig, legenda=False)
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

    with col2:
        fig = px.bar(
            tab,
            x="bioma",
            y="n_focos",
            color="ano_str",
            barmode="group",
            color_discrete_map=cores_anos_plotly(anos, ano_atual),
            labels={"bioma": "Bioma", "n_focos": "Número de focos", "ano_str": "Ano"},
            title="Comparação histórica por bioma",
        )
        configurar_figura(fig, legenda=True)
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


def aba_dados(base_f: pd.DataFrame, dados: dict, ano_ref: int) -> None:
    anos = dados["anos"]
    wide = resumo_municipal(base_f, anos, dados["geo"])
    wide = adicionar_metricas_historicas(wide, anos, ano_ref)
    col_ref = f"focos_{ano_ref}"

    tabela = wide[[
        "nome_original", col_ref, "media_historica", "maximo_historico",
        "variacao_vs_media_pct"
    ]].copy()
    tabela.columns = [
        "Município", f"Focos {ano_ref}", "Média histórica",
        "Máximo histórico", "Variação vs média (%)"
    ]
    tabela = tabela.sort_values(f"Focos {ano_ref}", ascending=False)

    busca = st.text_input("Buscar município")
    if busca.strip():
        tabela = tabela[
            tabela["Município"].astype(str).str.contains(busca, case=False, na=False)
        ]

    st.dataframe(tabela, use_container_width=True, hide_index=True, height=600)
    csv_bytes = tabela.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        "Baixar tabela CSV",
        data=csv_bytes,
        file_name=f"focos_fogo_dash_municipios_{ano_ref}.csv",
        mime="text/csv",
    )


@st.fragment(run_every=f"{AUTO_REFRESH_SECONDS}s")
def monitorar_snapshot() -> None:
    """Verifica o snapshot sem recarregar a página quando nada mudou."""
    atual = assinatura_snapshot()
    anterior = st.session_state.get("_focos_snapshot_assinatura")
    if anterior is None:
        st.session_state["_focos_snapshot_assinatura"] = atual
        return
    if atual != anterior:
        st.session_state["_focos_snapshot_assinatura"] = atual
        st.cache_data.clear()
        st.rerun()


def render_dashboard() -> None:
    st.set_page_config(
        page_title="Focos de Calor — Goiás",
        page_icon="🔥",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    embutido = modo_embutido()
    aplicar_css(embutido=embutido)

    criar_diretorios()

    # O dashboard público nunca faz download. O cron publica um novo SQLite
    # de forma atômica; assim vários usuários podem acessar sem disputar a atualização.
    if not SNAPSHOT_DB.exists() or SNAPSHOT_DB.stat().st_size == 0:
        st.error("A base do dashboard ainda não foi preparada.")
        st.code("python focos_fogo_dash.py --update-only --force")
        st.stop()

    assinatura = assinatura_snapshot()
    if "_focos_snapshot_assinatura" not in st.session_state:
        st.session_state["_focos_snapshot_assinatura"] = assinatura

    # A cada 10 minutos verifica apenas a assinatura dos arquivos. A sessão só é
    # recarregada quando o cron publicou um snapshot diferente.
    monitorar_snapshot()

    try:
        dados = carregar_dados_dashboard(assinatura)
    except Exception as erro:
        st.error(f"Erro carregando a base histórica: {erro}")
        st.info(
            "Execute o atualizador para reconstruir o snapshot: "
            "python focos_fogo_dash.py --update-only --force"
        )
        st.stop()

    cabecalho(dados, embutido=embutido)

    marker = ler_marker()
    if marker.get("status") == "erro":
        st.warning(
            "A atualização mais recente falhou. O painel continua usando o último "
            "snapshot válido. Consulte data/cache/dashboard_update.log no servidor."
        )
    if pd.Timestamp(dados["data_corte"]).normalize() < agora_local():
        st.warning(
            f"Base disponível até {dados['data_corte']:%d/%m/%Y}. "
            "A atualização diária ainda não foi publicada para hoje."
        )

    ano_ref, bioma, municipio = controles_topo(dados)
    base_f = filtrar_bioma(dados["base_comp"], bioma)

    tab1, tab2, tab3, tab4, tab5 = st.tabs([
        "Visão geral", "Municípios", "Mapa", "Biomas", "Dados"
    ])

    with tab1:
        aba_visao_geral(base_f, dados, ano_ref)
    with tab2:
        aba_municipio(base_f, dados, ano_ref, municipio)
    with tab3:
        aba_mapa(base_f, dados, ano_ref)
    with tab4:
        aba_biomas(base_f, dados, ano_ref)
    with tab5:
        aba_dados(base_f, dados, ano_ref)

    st.divider()
    meta = dados.get("snapshot_meta", {})
    st.caption(
        "Fonte: Programa Queimadas/INPE | Satélite de referência: AQUA_M-T | "
        f"Janela comparável: 01/01–{dados['data_corte']:%d/%m}. "
        + (f"Base publicada: {meta.get('gerado_em', 'não informada')}" if meta else "")
    )


# =============================================================================
# CLI PARA CRON
# =============================================================================

def parse_cli() -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument(
        "--update-only",
        action="store_true",
        help="Atualiza o ano corrente e encerra; indicado para cron.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Força novo download mesmo se o cache já tiver sido atualizado hoje.",
    )
    parser.add_argument(
        "--snapshot-only",
        action="store_true",
        help="Reconstrói o SQLite do dashboard a partir dos arquivos locais, sem download.",
    )
    args, _ = parser.parse_known_args()
    return args


def executando_no_streamlit() -> bool:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        return get_script_run_ctx() is not None
    except Exception:
        return False


def main() -> int:
    args = parse_cli()

    if args.snapshot_only:
        criar_diretorios()
        try:
            info = construir_snapshot_dashboard(data_corte=agora_local())
            salvar_marker(
                "ok", "Snapshot reconstruído a partir dos arquivos locais",
                ano=int(agora_local().year), n_registros=info.get("n_focos_go"),
            )
            registrar_log("Snapshot local reconstruído com sucesso.")
            return 0
        except Exception as erro:
            registrar_log(f"Reconstrução do snapshot falhou: {erro}")
            return 1

    if args.update_only:
        criar_diretorios()
        try:
            ok, msg = garantir_atualizacao_diaria(force=args.force)
            registrar_log(msg)
            return 0 if ok else 1
        except Exception as erro:
            registrar_log(f"Atualização falhou: {erro}")
            return 1

    if executando_no_streamlit():
        render_dashboard()
        return 0

    print(
        "Este arquivo contém o atualizador e o dashboard em um único script.\n\n"
        "1) Atualize os dados e publique o snapshot:\n"
        "  python focos_fogo_dash.py --update-only --force\n\n"
        "2) Abra o dashboard:\n"
        "  python -m streamlit run focos_fogo_dash.py\n\n"
        "Cron diário:\n"
        "  python focos_fogo_dash.py --update-only\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

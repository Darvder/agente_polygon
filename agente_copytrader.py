#!/usr/bin/env python3
"""
agente_copytrader.py
Copia las operaciones de los traders más exitosos de Polymarket de forma automatizada (Paper Trading).
Implementa filtros de slippage y sincronización por posiciones abiertas (failsafe).
"""

import os
import json
import time
import csv
import copy
import re
import logging
import requests
import pandas as pd
from datetime import datetime

# TZ setup
os.environ['TZ'] = 'America/Guayaquil'

# Logger setup
os.makedirs("datos_polymarket/logs", exist_ok=True)
os.makedirs("datos_polymarket/copy_trading", exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    handlers=[
        logging.FileHandler("datos_polymarket/logs/agente_copytrader.log"),
        logging.StreamHandler()
    ]
)
log = logging.getLogger("copytrader")

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*"
}

# Rutas de archivos
DIR_COPY = "datos_polymarket/copy_trading"
FILE_CONFIG = os.path.join(DIR_COPY, "config_copy.json")
FILE_ESTADO = os.path.join(DIR_COPY, "estado_copy.json")
FILE_LIBRO = os.path.join(DIR_COPY, "libro_copy.csv")
FILE_CACHE = os.path.join(DIR_COPY, "trades_cache.json")
FILE_TELEMETRIA_CLOB = os.path.join(DIR_COPY, "telemetria_clob.csv")

# Columnas oficiales para el libro de copy-trading
COLUMNAS_LIBRO = [
    'fecha_entrada', 'fecha_entrada_dt', 'target_wallet', 'market_id', 'condition_id', 
    'token_id', 'pregunta', 'outcome', 'precio_token_entrada', 'precio_actual', 
    'precio_cierre', 'pct_cambio', 'monto_usdc', 'estado', 'fecha_cierre_real', 
    'pnl_realizado', 'razon_cierre', 'tx_hash'
]

# Columnas para telemetría pasiva del orderbook CLOB (solo lectura, no altera la estrategia)
COLUMNAS_TELEMETRIA_CLOB = [
    'timestamp', 'agente', 'tx_hash', 'market_id', 'condition_id', 'token_id',
    'target_wallet', 'pregunta', 'outcome', 'target_price', 'precio_gamma',
    'monto_usdc', 'shares_estimadas', 'cumple_min_5_shares', 'volume_num',
    'best_bid', 'best_ask', 'bid_size', 'ask_size', 'spread_abs', 'spread_pct',
    'slippage_ask_vs_gamma_pct'
]

# Palabras clave para filtrado estricto de apuestas deportivas y esports
SPORTS_KEYWORDS = [
    ' vs ', ' vs. ', ' v ', ' o/u ', 'over/under', 'spread:', 'handicap',
    'game 1', 'game 2', 'game 3', 'map 1', 'map 2', 'map 3', 'bo1', 'bo3', 'bo5',
    'tennis', 'atp', 'wta', 'rolex masters', 'chisinau', 'qualification',
    'esports', 'counter-strike', 'dota 2', 'valorant', 'league of legends', 'lol:',
    'nfl', 'nba', 'mlb', 'nhl', 'premier league', 'champions league', 'la liga', 'serie a',
    'fc ', ' cf', ' united', 'fc:', 'sc:', 'real madrid', 'barcelona', 'liverpool',
    'touchdown', 'quarterback', 'field goal', 'halftime', 'ballon d\'or', 'jets', 'browns',
    'eagles', 'jaguars', 'texans', 'dodgers', 'brewers', 'broncos', 'chargers',
    'roma', 'galatasaray', 'sporting cp', 'dortmund', 'once caldas', 'nashville sc', 'guadalajara'
]

def es_mercado_deportivo_o_esports(title="", slug=""):
    """Identifica si un mercado es de apuestas deportivas o esports de alta latencia/resolución rápida."""
    tl = f" {str(title).lower()} {str(slug).lower()} "
    if re.search(r'win on 20\d\d', tl):
        return True
    return any(k in tl for k in SPORTS_KEYWORDS)

# Configuración por defecto
DEFAULT_CONFIG = {
    "wallets_to_copy": [
        "0x96cfcb0c30942cfcd1cdf76c7d408794d66b1acb", # mintblade
        "0x5e4c3b5b81171e2ca4ab776ac0d6bba787f9dba2", # endlessFate
        "0x59151ed846c13dc0f004b856a8be325ad571db2b", # Selective Whale
        "0x5eeb2911bf927d7ded5fccf150293105ef7e01b2", # Whale Top +$93.32
        "0x06dc51826bc524d9a83770e7de9dd7e005b04524", # Whale 81.8% WR +$75.40
        "0xce0b1054a2adb61a3efe8bcd42acc8d40154b974"  # Whale 100% WR +$38.30
    ],
    "blacklist_wallets": [
        "0x821dab0565ebf5b327f51db06223fdcfe01acf16", # Toxic sports gambler -$124
        "0x9b11866433281ade9f2811dbde8acdefc45f5375",
        "0xf4ec03081af3116b77f0d52c109c6828ff0ec574",
        "0x67542c3219b37fd1610aad290676ff91cdbfe3bc",
        "0x70dc005e4abe3a4f66d80686372535219fe11dfd",
        "0xb5527654d309c6617addabbb64e47931cf35b70c",
        "0xa98a9d23e7211c22d2259b68b1bc9d47b3013b92",
        "0xf403a1583d518513c1341347a785805fc7cf8a59",
        "0x168fd826a1f30c1752f221b74a7a1316c54f6424",
        "0x1720de39dda935fd8fedb01a88cf971b55ac3c09",
        "0x901515976ced8fa2025b75140814d79f77e7281f",
        "0x746069033ad4443923096e6dfdea54ffccd7de6e",
        "0x06a9865f05e5f379840e6df4feadc98892571a49",
        "0x241adda58ed48866f0deec7867731dd84c5ba9c8",
        "0x5102078b37376025b1529516409c56f7a5ff7b08",
        "0x5bfe9469c7c4035325024c846bc530c9d29e3258",
        "0x274fc19df5ec819e9e481959a00390db549c971a",
        "0x6f11bcdd1e09a7109b61e6c26ddbcfe3f204c524",
        "0xdbe8f1f08120ef7996df79ae1e6ef35887b61141",
        "0xf7f67ecde5cfb6fd4e30edadb19a7c53f9e8e517",
        "0xe9076a87c5ed90ef16e6fe6529c943baeca0cff6",
        "0x13659c6a1aacd0e3bcb022e06261fff367f6c82a",
        "0xec5625bde94bdf224d6d941e612a403989921816",
        "0x26437896ed9dfeb2f69765edcafe8fdceaab39ae",
        "0x4addc66860b349959cb5070a83dbd9eeb6836fe5",
        "0x84cfffc3f16dcc353094de30d4a45226eccd2f63",
        "0xde9f7f4e77a1595623ceb58e469f776257ccd43c",
        "0xdc41c39b95453c943174f369926018f6963bdd7e",
        "0xb84510a7968bfe807842e026a3318e37b3937ade",
        "0x1d300b022693462bd2ae4e1f63d23da3bc481192",
        "0x7025570d44fc04948ef4040e1cc26b0fec31dcfe",
        "0xca5f15ee1795b7d3df5ce1767ac5570badae41f5",
        "0x8b3ea124d951b6b140c1e7fef0f9e1a65d834d6c",
        "0xea54aa79516cbdbb5f758bccd0da69edbba4524a",
        "0x9242a1b5ad76fdfb4edc4ba6a08d6db8476d8090"
    ],
    "enable_dynamic_whales": True,
    "dynamic_whale_limit": 4,
    "min_whale_trade_usd": 150.0,
    "filter_sports": True,
    "max_positions": 25,
    "max_positions_per_wallet": 4,
    "min_capital_per_trade": 8.0,
    "max_capital_per_trade": 25.0,
    "risk_pct_per_trade": 0.018,
    "stop_loss_pct": -0.50,
    "take_profit_pct": 0.60,
    "max_slippage": 0.06,
    "min_price": 0.15,
    "max_price": 0.85,
    "min_volume": 3000
}

DEFAULT_ESTADO = {
    "capital_inicial": 1000.0,
    "capital_actual": 1000.0,
    "capital_en_riesgo": 0.0,
    "n_ciclos": 0,
    "ultima_corrida": "—",
    "n_tp": 0,
    "n_sl": 0,
    "n_time": 0
}

def calcular_tamano_posicion_copy(estado, precio_token, slippage, max_slippage, trade_whale, config):
    """
    Calcula el tamaño de posición óptimo dinámico ajustado por retorno / unidad de riesgo para el Agente Macro ($1,000).
    - Escala automáticamente el rango según el capital acumulado (interés compuesto).
    - Base de riesgo sobre el capital total (equity = efectivo + riesgo).
    - Asimetría de pago (Risk/Reward): beneficia cuotas asimétricas, penaliza cuotas caras con poco upside.
    - Fricción de slippage: reduce el monto si el slippage es alto.
    - Convicción de la ballena: pondera según el volumen real invertido por la ballena.
    """
    capital_actual = float(estado.get("capital_actual", 1000.0))
    capital_riesgo = float(estado.get("capital_en_riesgo", 0.0))
    equity_total = max(100.0, capital_actual + capital_riesgo)

    # Escalado automático proporcional al equity acumulado (Interés Compuesto)
    cap_inicial = float(estado.get("capital_inicial", 1000.0))
    escala = max(0.5, equity_total / cap_inicial)
    min_cap = round(float(config.get("min_capital_per_trade", 8.0)) * escala, 2)
    max_cap = round(float(config.get("max_capital_per_trade", 25.0)) * escala, 2)
    risk_pct = float(config.get("risk_pct_per_trade", 0.018))  # ~1.8% del balance total

    # 1. Base proporcional de capital
    tamano_base = equity_total * risk_pct

    # 2. Factor de asimetría retorno/riesgo (Payout ratio R = (1 - p) / p)
    # Token a 0.50 -> neutral (1.0). Token a 0.30 -> alto upside (1.25). Token a 0.80 -> bajo upside (0.65)
    p = max(0.05, min(0.95, float(precio_token)))
    factor_asimetria = max(0.60, min(1.25, (1.0 - p) / 0.50))

    # 3. Factor de fricción por slippage
    # A mayor slippage, menor tamaño para mitigar degradación de retorno
    slip_ratio = min(1.0, max(0.0, float(slippage) / max(0.001, float(max_slippage))))
    factor_slippage = max(0.70, 1.0 - (slip_ratio * 0.35))

    # 4. Factor de convicción de la Ballena (volumen de la orden de la ballena)
    whale_shares = float(trade_whale.get("size", 0.0) or 0.0)
    whale_target_p = float(trade_whale.get("price", p) or p)
    volumen_ballena_usdc = whale_shares * whale_target_p

    if volumen_ballena_usdc >= 2000.0:
        factor_ballena = 1.15
    elif volumen_ballena_usdc >= 500.0:
        factor_ballena = 1.05
    elif volumen_ballena_usdc <= 150.0:
        factor_ballena = 0.85
    else:
        factor_ballena = 1.00

    # 5. Cálculo consolidado
    tamano_calc = tamano_base * factor_asimetria * factor_slippage * factor_ballena
    tamano_final = round(max(min_cap, min(max_cap, tamano_calc)), 2)

    # Asegurar no exceder el efectivo disponible
    tamano_final = min(tamano_final, capital_actual)
    return tamano_final

# ── Funciones Agente Copy-Trader Micro ($70) ─────────────────────────

def obtener_o_iniciar_micro(estado):
    """
    Inicializa o retorna el estado de la simulación del Agente Espejo Micro ($70).
    Se almacena directamente dentro de estado['simulacion_micro'] para persistir
    automáticamente en GitHub Actions sin necesidad de modificar los workflows.
    """
    if "simulacion_micro" not in estado or not isinstance(estado["simulacion_micro"], dict):
        estado["simulacion_micro"] = {
            "capital_inicial": 70.0,
            "capital_actual": 70.0,
            "capital_en_riesgo": 0.0,
            "max_positions": 18,
            "max_positions_per_wallet": 3,
            "min_capital_per_trade": 3.0,
            "max_capital_per_trade": 4.0,
            "risk_pct_per_trade": 0.050,  # ~5.0% ($3.50 base)
            "take_profit_pct": 0.60,
            "stop_loss_pct": -0.50,
            "n_tp": 0,
            "n_sl": 0,
            "posiciones_abiertas": [],
            "historial_cerradas": []
        }
    micro = estado["simulacion_micro"]
    micro.setdefault("capital_inicial", 70.0)
    micro.setdefault("capital_actual", 70.0)
    micro.setdefault("capital_en_riesgo", 0.0)
    # Parámetros actualizados para cartera de 18 posiciones concurrentes
    micro["max_positions"] = 18
    micro["max_positions_per_wallet"] = 3
    # Escalado automático proporcional al capital acumulado (Interés Compuesto)
    cap_inicial = float(micro.get("capital_inicial", 70.0))
    cap_total = float(micro.get("capital_actual", 70.0)) + float(micro.get("capital_en_riesgo", 0.0))
    escala = max(0.5, cap_total / cap_inicial)
    micro["min_capital_per_trade"] = round(3.0 * escala, 2)
    micro["max_capital_per_trade"] = round(4.0 * escala, 2)
    micro["risk_pct_per_trade"] = 0.050
    micro["take_profit_pct"] = 0.60
    micro["stop_loss_pct"] = -0.50
    micro.setdefault("n_tp", 0)
    micro.setdefault("n_sl", 0)
    micro.setdefault("posiciones_abiertas", [])
    micro.setdefault("historial_cerradas", [])
    return micro

def calcular_tamano_posicion_micro(micro, precio_token, slippage, max_slippage, trade_whale):
    """
    Calcula el tamaño de posición óptimo dinámico para el Agente Micro ($70).
    Escala automáticamente el rango según el capital acumulado (interés compuesto),
    manteniendo la base de ~5.0% de riesgo por trade y aplicando los factores
    cuantitativos de asimetría de pago, fricción de slippage y convicción de ballena.
    """
    capital_actual = float(micro.get("capital_actual", 70.0))
    capital_riesgo = float(micro.get("capital_en_riesgo", 0.0))
    equity_total = max(30.0, capital_actual + capital_riesgo)

    # Escalado automático proporcional al equity acumulado
    cap_inicial = float(micro.get("capital_inicial", 70.0))
    escala = max(0.5, equity_total / cap_inicial)
    min_cap = round(3.0 * escala, 2)
    max_cap = round(4.0 * escala, 2)
    risk_pct = float(micro.get("risk_pct_per_trade", 0.050))

    # 1. Base proporcional (5.0% del equity total)
    tamano_base = equity_total * risk_pct

    # 2. Factor de asimetría retorno/riesgo
    p = max(0.05, min(0.95, float(precio_token)))
    factor_asimetria = max(0.60, min(1.25, (1.0 - p) / 0.50))

    # 3. Factor de fricción por slippage
    slip_ratio = min(1.0, max(0.0, float(slippage) / max(0.001, float(max_slippage))))
    factor_slippage = max(0.70, 1.0 - (slip_ratio * 0.35))

    # 4. Factor de convicción de la Ballena
    whale_shares = float(trade_whale.get("size", 0.0) or 0.0)
    whale_target_p = float(trade_whale.get("price", p) or p)
    volumen_ballena_usdc = whale_shares * whale_target_p

    if volumen_ballena_usdc >= 2000.0:
        factor_ballena = 1.15
    elif volumen_ballena_usdc >= 500.0:
        factor_ballena = 1.05
    elif volumen_ballena_usdc <= 150.0:
        factor_ballena = 0.85
    else:
        factor_ballena = 1.00

    tamano_calc = tamano_base * factor_asimetria * factor_slippage * factor_ballena
    tamano_final = round(max(min_cap, min(max_cap, tamano_calc)), 2)
    tamano_final = min(tamano_final, capital_actual)
    return tamano_final

# ── Inicializadores de archivos ────────────────────────────────────

def cargar_config():
    """Carga configuración fusionando siempre DEFAULT_CONFIG con el archivo en disco para garantizar persistencia de la blacklist y parámetros de riesgo."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if os.path.exists(FILE_CONFIG):
        try:
            with open(FILE_CONFIG) as f:
                disk_cfg = json.load(f)
                if isinstance(disk_cfg, dict):
                    for k, v in disk_cfg.items():
                        if k == "blacklist_wallets":
                            def_bl = set(w.lower() for w in DEFAULT_CONFIG.get("blacklist_wallets", []))
                            disk_bl = set(w.lower() for w in (v or []))
                            cfg[k] = list(def_bl.union(disk_bl))
                        else:
                            cfg[k] = v
        except Exception as e:
            log.warning(f"Error cargando config desde {FILE_CONFIG}: {e}")
    # Asegurar que ninguna wallet en blacklist permanezca en wallets_to_copy
    bl_set = set(w.lower() for w in cfg.get("blacklist_wallets", []))
    cfg["wallets_to_copy"] = [w for w in cfg.get("wallets_to_copy", []) if w.lower() not in bl_set]

    # Guardar configuración consolidada en disco
    try:
        with open(FILE_CONFIG, "w") as f:
            json.dump(cfg, f, indent=2)
    except Exception as e:
        log.warning(f"Error guardando config consolidada en {FILE_CONFIG}: {e}")
    return cfg

def cargar_estado():
    if os.path.exists(FILE_ESTADO):
        with open(FILE_ESTADO) as f:
            return json.load(f)
    with open(FILE_ESTADO, "w") as f:
        json.dump(DEFAULT_ESTADO, f, indent=2)
    return DEFAULT_ESTADO

def guardar_estado(e):
    with open(FILE_ESTADO, "w") as f:
        json.dump(e, f, indent=2)

def cargar_libro():
    if os.path.exists(FILE_LIBRO):
        try:
            df = pd.read_csv(FILE_LIBRO)
            str_cols = ['fecha_entrada', 'fecha_entrada_dt', 'target_wallet', 'market_id', 
                        'condition_id', 'token_id', 'pregunta', 'outcome', 'estado', 
                        'fecha_cierre_real', 'razon_cierre', 'tx_hash']
            for c in str_cols:
                if c in df.columns:
                    df[c] = df[c].fillna('').astype(str).str.strip()
            return df
        except pd.errors.EmptyDataError:
            return pd.DataFrame(columns=COLUMNAS_LIBRO)
    return pd.DataFrame(columns=COLUMNAS_LIBRO)

def guardar_libro(df):
    df.to_csv(FILE_LIBRO, index=False)

def cargar_cache():
    if os.path.exists(FILE_CACHE):
        with open(FILE_CACHE) as f:
            return set(json.load(f))
    return set()

def guardar_cache(c):
    with open(FILE_CACHE, "w") as f:
        json.dump(list(c), f)

def registrar_prioridad_hibrido(market_id, pregunta, wallet, whale_signal):
    archivo_queue = "datos_polymarket/paper_trading/priority_queue.json"
    queue = []
    if os.path.exists(archivo_queue):
        try:
            with open(archivo_queue, "r") as f:
                queue = json.load(f)
        except:
            pass
    # Evitar duplicados en la cola
    if not any(str(item["id"]) == str(market_id) for item in queue):
        queue.append({
            "id": market_id,
            "pregunta": pregunta,
            "ts": datetime.now().isoformat(),
            "origen": "whale_copytrader",
            "whale_wallet": wallet,
            "whale_signal": whale_signal
        })
        try:
            with open(archivo_queue, "w") as f:
                json.dump(queue, f, indent=2)
            log.info(f"📌 [PRIORIDAD] Mercado de Whale ({wallet[:10]}...) registrado para el Híbrido: {pregunta[:35]}... ({whale_signal})")
        except Exception as e:
            log.warning(f"Error escribiendo priority_queue.json: {e}")

# ── Conectores de API ──────────────────────────────────────────────

def obtener_datos_mercado(condition_id, token_id=None):
    """Consulta la Gamma API para obtener metadatos y precios del mercado."""
    time.sleep(1.0)
    url = "https://gamma-api.polymarket.com/markets"
    try:
        if condition_id:
            r = requests.get(url, params={"condition_ids": condition_id}, headers=DEFAULT_HEADERS, timeout=12)
            if r.status_code == 200 and r.json():
                return r.json()[0]
            
            # Intento 2: Buscar en mercados cerrados
            time.sleep(1.0)
            r = requests.get(url, params={"condition_ids": condition_id, "closed": "true"}, headers=DEFAULT_HEADERS, timeout=12)
            if r.status_code == 200 and r.json():
                return r.json()[0]
        
        # Intento 3: Fallback por CLOB token ID si condition_ids no arrojó resultados
        if token_id:
            time.sleep(1.0)
            r = requests.get(url, params={"clob_token_ids": token_id}, headers=DEFAULT_HEADERS, timeout=12)
            if r.status_code == 200 and r.json():
                return r.json()[0]
    except Exception as e:
        log.warning(f"Error consultando Gamma API para condition_id {str(condition_id)[:10]}: {e}")
    return None

def obtener_datos_mercado_por_id(market_id):
    """Consulta la Gamma API para obtener metadatos de un mercado por su ID."""
    if not market_id or pd.isna(market_id):
        return None
    try:
        mid_str = str(int(float(market_id)))
    except:
        mid_str = str(market_id).strip()
    if not mid_str or mid_str == "" or mid_str == "nan":
        return None
        
    time.sleep(1.0)
    url = f"https://gamma-api.polymarket.com/markets/{mid_str}"
    try:
        r = requests.get(url, headers=DEFAULT_HEADERS, timeout=12)
        if r.status_code == 200:
            return r.json()
    except Exception as e:
        log.warning(f"Error consultando Gamma API para market_id {mid_str}: {e}")
    return None

def obtener_orderbook_clob(token_id):
    """Consulta el orderbook público del CLOB de Polymarket (best bid/ask y tamaño) en modo solo lectura."""
    if not token_id:
        return {}
    url = "https://clob.polymarket.com/book"
    p = _get_proxies()
    try:
        r = requests.get(url, params={"token_id": str(token_id)}, headers=DEFAULT_HEADERS, proxies=p, timeout=5)
        if r.status_code != 200:
            return {}
        data = r.json() or {}
        bids = data.get("bids") or []
        asks = data.get("asks") or []

        best_bid, bid_size = None, None
        best_ask, ask_size = None, None

        if bids:
            top_bid = max(bids, key=lambda x: float(x.get("price", 0) or 0))
            best_bid = float(top_bid.get("price"))
            bid_size = float(top_bid.get("size", 0) or 0)
        if asks:
            top_ask = min(asks, key=lambda x: float(x.get("price", 1) or 1))
            best_ask = float(top_ask.get("price"))
            ask_size = float(top_ask.get("size", 0) or 0)

        spread_abs = round(best_ask - best_bid, 4) if (best_ask is not None and best_bid is not None) else None
        mid = ((best_ask + best_bid) / 2.0) if (best_ask is not None and best_bid is not None) else None
        spread_pct = round((spread_abs / mid) * 100.0, 2) if (spread_abs is not None and mid and mid > 0) else None

        return {
            "best_bid": round(best_bid, 4) if best_bid is not None else "",
            "best_ask": round(best_ask, 4) if best_ask is not None else "",
            "bid_size": round(bid_size, 2) if bid_size is not None else "",
            "ask_size": round(ask_size, 2) if ask_size is not None else "",
            "spread_abs": spread_abs if spread_abs is not None else "",
            "spread_pct": spread_pct if spread_pct is not None else "",
        }
    except Exception as e:
        log.warning(f"Telemetría CLOB omitida para token {str(token_id)[:10]}: {e}")
        return {}

def registrar_telemetria_clob(agente, tx_hash, market_id, condition_id, token_id, wallet,
                              pregunta, outcome, target_price, precio_gamma, monto_usdc,
                              volume_num, book_info):
    """Registra telemetría pasiva de ejecución real en telemetria_clob.csv sin alterar ni bloquear trades."""
    try:
        os.makedirs(DIR_COPY, exist_ok=True)
        archivo_nuevo = not os.path.exists(FILE_TELEMETRIA_CLOB) or os.path.getsize(FILE_TELEMETRIA_CLOB) == 0
        shares_est = (float(monto_usdc) / float(precio_gamma)) if precio_gamma and float(precio_gamma) > 0 else 0.0
        best_ask = book_info.get("best_ask", "") if book_info else ""
        slip_ask_gamma = ""
        if best_ask != "" and precio_gamma and float(precio_gamma) > 0:
            slip_ask_gamma = round(((float(best_ask) - float(precio_gamma)) / float(precio_gamma)) * 100.0, 2)

        row = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "agente": agente,
            "tx_hash": tx_hash,
            "market_id": market_id,
            "condition_id": condition_id,
            "token_id": token_id,
            "target_wallet": wallet,
            "pregunta": str(pregunta)[:70],
            "outcome": outcome,
            "target_price": round(float(target_price), 4) if target_price is not None else "",
            "precio_gamma": round(float(precio_gamma), 4) if precio_gamma is not None else "",
            "monto_usdc": round(float(monto_usdc), 2),
            "shares_estimadas": round(shares_est, 2),
            "cumple_min_5_shares": shares_est >= 5.0,
            "volume_num": round(float(volume_num), 2) if volume_num is not None else "",
            "best_bid": book_info.get("best_bid", "") if book_info else "",
            "best_ask": best_ask,
            "bid_size": book_info.get("bid_size", "") if book_info else "",
            "ask_size": book_info.get("ask_size", "") if book_info else "",
            "spread_abs": book_info.get("spread_abs", "") if book_info else "",
            "spread_pct": book_info.get("spread_pct", "") if book_info else "",
            "slippage_ask_vs_gamma_pct": slip_ask_gamma,
        }
        with open(FILE_TELEMETRIA_CLOB, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNAS_TELEMETRIA_CLOB)
            if archivo_nuevo:
                writer.writeheader()
            writer.writerow(row)
    except Exception as e:
        log.warning(f"No se pudo guardar telemetría CLOB: {e}")

def _get_proxies():
    proxy = os.environ.get("PROXY_URL", "").strip()
    return {"http": proxy, "https": proxy} if proxy else None

def _extraer_activos_cartera(posiciones):
    """Extrae un dict {token_id: shares} de las posiciones abiertas del trader, compatible con Data API v1 y v2."""
    activos = {}
    for p in (posiciones or []):
        t_id = str(p.get("token_id") or p.get("asset") or "")
        if not t_id or t_id == "None":
            continue
        sz = float(p.get("current_size") or p.get("size") or p.get("total_size") or 0.0)
        if sz > 0:
            activos[t_id] = sz
    return activos

def obtener_ballenas_dinamicas(limite=4, blacklist=None, df_historial=None, min_trade_usd=250.0):
    """
    Descubre dinámicamente billeteras ballena de alta convicción:
    1. Pondera por volumen USDC real (mínimo $250 por orden para descartar micro-degens y ruido).
    2. Excluye billeteras en blacklist oficial y aquellas con P&L negativo acumulado en nuestro libro.
    3. Excluye mercados de micro-temporalidad (5m, 15m updown).
    """
    url = "https://data-api.polymarket.com/v2/trades"
    p = _get_proxies()
    blacklist_set = set(w.lower() for w in (blacklist or []))

    # Auto-pruning de billeteras con PnL neto negativo histórico o racha perdedora reciente (Rolling Window)
    losing_wallets = set()
    if df_historial is not None and not df_historial.empty and 'pnl_realizado' in df_historial.columns:
        c = df_historial[df_historial['estado'] == 'CERRADA']
        if not c.empty and 'target_wallet' in c.columns:
            for w_addr, grp in c.groupby('target_wallet'):
                w_str = str(w_addr).lower()
                # 1. PnL histórico total
                pnl_total = float(grp['pnl_realizado'].sum())
                ops_total = len(grp)
                wr_total = float((grp['pnl_realizado'] > 0).mean())
                if pnl_total < -15.0 or (ops_total >= 8 and wr_total < 0.42):
                    losing_wallets.add(w_str)
                    continue
                # 2. Ventana móvil reciente (últimas 12 operaciones de la wallet)
                grp_reciente = grp.tail(12)
                pnl_reciente = float(grp_reciente['pnl_realizado'].sum())
                ops_reciente = len(grp_reciente)
                wr_reciente = float((grp_reciente['pnl_realizado'] > 0).mean())
                if pnl_reciente < -10.0 or (ops_reciente >= 5 and wr_reciente < 0.40):
                    losing_wallets.add(w_str)

    try:
        r = requests.get(url, params={"limit": 1000}, headers=DEFAULT_HEADERS, timeout=12, **({"proxies": p} if p else {}))
        if r.status_code == 200:
            res = r.json()
            trades = res.get("data", []) if isinstance(res, dict) else (res if isinstance(res, list) else [])
            volumen_por_wallet = {}
            for t in trades:
                title = t.get("title") or ""
                slug = t.get("slug") or ""
                title_lower = title.lower()
                slug_lower = slug.lower()
                if "updown" in slug_lower or "up or down" in title_lower or "5m" in slug_lower or "15m" in slug_lower:
                    continue
                # Descartar apostadores deportivos y esports del descubrimiento de ballenas
                if es_mercado_deportivo_o_esports(title, slug):
                    continue
                w = t.get("proxy_wallet") or t.get("proxyWallet") or t.get("user")
                if not w or not isinstance(w, str) or not w.startswith("0x"):
                    continue
                w_lower = w.lower()
                if w_lower in blacklist_set or w_lower in losing_wallets:
                    continue
                shares = float(t.get("size", 0.0) or 0.0)
                price = float(t.get("price", 0.0) or 0.0)
                usd_vol = shares * price
                # Solo considerar órdenes institucionales/ballenas reales (> $250 USDC)
                if usd_vol >= min_trade_usd:
                    volumen_por_wallet[w] = volumen_por_wallet.get(w, 0.0) + usd_vol
            top_wallets = [w for w, _ in sorted(volumen_por_wallet.items(), key=lambda x: x[1], reverse=True)]
            return top_wallets[:limite]
    except Exception as e:
        log.warning(f"Error en descubrimiento dinámico de Whales: {e}")
    return []

def obtener_transacciones_usuario(wallet):
    """Consulta las transacciones de un usuario en la data-api v2 (limitado a las 20 más recientes)."""
    time.sleep(0.2)
    url = "https://data-api.polymarket.com/v2/trades"
    p = _get_proxies()
    try:
        r = requests.get(url, params={"user": wallet, "limit": 20}, headers=DEFAULT_HEADERS, timeout=12, **({"proxies": p} if p else {}))
        if r.status_code == 200:
            res = r.json()
            return res.get("data", []) if isinstance(res, dict) else (res if isinstance(res, list) else [])
    except Exception as e:
        log.warning(f"Error consultando trades para wallet {wallet[:10]}: {e}")
    return []

def obtener_posiciones_usuario(wallet):
    """Consulta la cartera abierta de posiciones del usuario en la data-api v2."""
    time.sleep(0.2)
    url = "https://data-api.polymarket.com/v2/positions"
    p = _get_proxies()
    try:
        r = requests.get(url, params={"user": wallet}, headers=DEFAULT_HEADERS, timeout=12, **({"proxies": p} if p else {}))
        if r.status_code == 200:
            res = r.json()
            return res.get("data", []) if isinstance(res, dict) else (res if isinstance(res, list) else [])
    except Exception as e:
        log.warning(f"Error consultando posiciones para wallet {wallet[:10]}: {e}")
    return []

# ── Lógica Principal de Copy-Trading ────────────────────────────────

async def procesar_copy_trading():
    log.info("="*55)
    log.info("🚀 INICIANDO CICLO DE COPY-TRADING v2 (Con Descubrimiento Dinámico)")
    log.info("="*55)

    config = cargar_config()
    estado = cargar_estado()
    df = cargar_libro()
    cache = cargar_cache()

    blacklist = set(w.lower() for w in config.get("blacklist_wallets", []))
    wallets = [w for w in config.get("wallets_to_copy", []) if w.lower() not in blacklist]
    
    # Descubrimiento dinámico de Whales activas
    if config.get("enable_dynamic_whales", True):
        limite_dinamico = config.get("dynamic_whale_limit", 4)
        min_trade_usd = float(config.get("min_whale_trade_usd", 250.0))
        ballenas_dinamicas = obtener_ballenas_dinamicas(limite=limite_dinamico, blacklist=blacklist, df_historial=df, min_trade_usd=min_trade_usd)
        if ballenas_dinamicas:
            nuevas_agregadas = 0
            for bw in ballenas_dinamicas:
                if bw not in wallets and bw.lower() not in blacklist:
                    wallets.append(bw)
                    nuevas_agregadas += 1
            log.info(f"🐋 [WHALE DISCOVERY] {len(ballenas_dinamicas)} ballenas activas de alto volumen ({nuevas_agregadas} nuevas para este ciclo). Total wallets a explorar: {len(wallets)}")
    capital_por_op = config.get("capital_per_trade", 25.0)
    max_slippage = config.get("max_slippage", 0.06)
    max_posiciones = config.get("max_positions", 35)
    max_posiciones_por_wallet = config.get("max_positions_per_wallet", 5)
    min_precio_config = config.get("min_price", 0.15)
    max_precio_config = config.get("max_price", 0.85)
    min_volumen_config = config.get("min_volume", 2000)

    # 1. Auditoría contable defensiva (Macro y Micro)
    if not df.empty:
        df['estado'] = df['estado'].astype(str).str.strip().str.upper()
        monto_riesgo_real = float(df[df['estado'] == 'ABIERTA']['monto_usdc'].sum())
        if float(estado.get("capital_en_riesgo", 0)) != monto_riesgo_real:
            desfase = float(estado.get("capital_en_riesgo", 0)) - monto_riesgo_real
            estado["capital_en_riesgo"] = monto_riesgo_real
            estado["capital_actual"] = round(float(estado.get("capital_actual", 1000.0) + desfase), 2)
            log.info(f"⚖️ [AUDITORÍA MACRO] Contabilidad unificada: Riesgo ajustado a ${monto_riesgo_real} USDC.")
            guardar_estado(estado)

    # Escalado automático proporcional al capital acumulado en Macro (Interés Compuesto)
    cap_inicial_macro = float(estado.get("capital_inicial", 1000.0))
    equity_macro = float(estado.get("capital_actual", 1000.0)) + float(estado.get("capital_en_riesgo", 0.0))
    escala_macro = max(0.5, equity_macro / cap_inicial_macro)
    min_macro_dyn = round(float(config.get("min_capital_per_trade", 8.0)) * escala_macro, 2)
    max_macro_dyn = round(float(config.get("max_capital_per_trade", 25.0)) * escala_macro, 2)
    log.info(f"📈 [INTERÉS COMPUESTO MACRO] Equity: ${equity_macro:,.2f} (Escala: {escala_macro:.2f}x). Rango por orden: ${min_macro_dyn:.2f} a ${max_macro_dyn:.2f} USDC.")

    # Inicializar y auditar simulación paralela Micro ($70)
    micro = obtener_o_iniciar_micro(estado)
    monto_riesgo_micro_real = round(sum(float(p.get("monto_usdc", 0.0)) for p in micro["posiciones_abiertas"]), 2)
    if round(float(micro.get("capital_en_riesgo", 0.0)), 2) != monto_riesgo_micro_real:
        desfase_micro = float(micro.get("capital_en_riesgo", 0.0)) - monto_riesgo_micro_real
        micro["capital_en_riesgo"] = monto_riesgo_micro_real
        micro["capital_actual"] = round(float(micro.get("capital_actual", 70.0)) + desfase_micro, 2)
        log.info(f"⚖️ [AUDITORÍA MICRO $70] Riesgo ajustado a ${monto_riesgo_micro_real} USDC. Efectivo: ${micro['capital_actual']} USDC.")
        guardar_estado(estado)

    max_posiciones_micro = int(micro.get("max_positions", 10))
    max_pos_wallet_micro = int(micro.get("max_positions_per_wallet", 2))

    # Contar cupo
    n_abiertas = len(df[df["estado"] == "ABIERTA"]) if not df.empty else 0
    cupo = max_posiciones - n_abiertas
    n_abiertas_micro = len(micro["posiciones_abiertas"])
    log.info(f"Cartera Macro ($1000): {n_abiertas}/{max_posiciones} ocupadas. Cupo: {cupo} | Micro ($70): {n_abiertas_micro}/{max_posiciones_micro} ocupadas.")

    # 2. Procesar transacciones recientes de cada billetera objetivo
    nuevas_posiciones = []
    nuevas_posiciones_micro = []
    market_cache = {}
    wallet_positions_cache = {}
    now_ts = time.time()
    max_age_sec = config.get("max_trade_age_hours", 2) * 3600  # Máximo 2 horas de antigüedad
    
    for wallet in wallets:

        log.info(f"Scouting wallet: {wallet[:15]}...")
        positions_trader = obtener_posiciones_usuario(wallet)
        active_assets = _extraer_activos_cartera(positions_trader)
        wallet_positions_cache[wallet] = active_assets

        trades = obtener_transacciones_usuario(wallet)
        if not trades:
            continue
            
        # Procesar cronológicamente (antiguas primero)
        trades_ordenados = sorted(trades, key=lambda x: x.get("timestamp", 0))

        for t in trades_ordenados:
            tx_hash = t.get("transaction_hash") or t.get("transactionHash")
            if not tx_hash or tx_hash in cache:
                continue

            # Filtro 0: Descartar micro-mercados de 5 minutos de BTC/ETH (HFT bots)
            title_lower = (t.get("title") or "").lower()
            slug_lower = (t.get("slug") or "").lower()
            if "updown" in slug_lower or "up or down" in title_lower:
                cache.add(tx_hash)
                continue

            # Filtro 0b: Descartar apuestas deportivas y esports (alta latencia, resolución inmediata y liquidación al 100%)
            if config.get("filter_sports", True) and es_mercado_deportivo_o_esports(title_lower, slug_lower):
                cache.add(tx_hash)
                continue

            # Filtro 1: Descartar transacciones de más de 2 horas (evitar copiar apuestas desactualizadas)
            ts = float(t.get("timestamp", 0))
            if ts > 0 and (now_ts - ts) > max_age_sec:
                cache.add(tx_hash)
                continue

            target_price = float(t.get("price", 0))
            # Filtro 2: Descartar en memoria si el precio de la ballena está fuera de rango (0 ms, sin llamadas API)
            if target_price < min_precio_config or target_price > max_precio_config:
                cache.add(tx_hash)
                continue

            side = str(t.get("side")).upper()
            condition_id = t.get("condition_id") or t.get("conditionId")
            asset_id = str(t.get("token_id") or t.get("asset") or "")
            pregunta = t.get("title", "")
            outcome_trader = t.get("outcome", "")

            # A. COMPRAR (BUY)
            if side == "BUY":
                # Filtro crítico: Si la ballena ya vendió o ya no mantiene esta posición abierta, NO COMPRAR
                if asset_id not in active_assets:
                    log.info(f"⏭️ [{pregunta[:30]}] Ballena ya no tiene esta posición abierta en su cartera. Omitiendo.")
                    cache.add(tx_hash)
                    continue

                # Consultar metadatos en Gamma API usando caché local por condition_id
                cache_key = condition_id if condition_id else asset_id
                if cache_key not in market_cache:
                    market_cache[cache_key] = obtener_datos_mercado(condition_id, token_id=asset_id)
                market = market_cache.get(cache_key)

                if market and market.get("active") and not market.get("closed"):
                    # Identificar qué token comprar (YES o NO)
                    whale_signal = "COMPRAR YES"
                    outcomes = market.get("outcomes", [])
                    if len(outcomes) >= 2 and outcome_trader != outcomes[0]:
                        whale_signal = "COMPRAR NO"
                    registrar_prioridad_hibrido(market.get("id"), pregunta, wallet, whale_signal)
                else:
                    cache.add(tx_hash)
                    continue

                # Identificar el índice del resultado
                token_ids = json.loads(market.get("clobTokenIds", "[]"))
                try:
                    outcome_idx = token_ids.index(asset_id)
                except ValueError:
                    log.warning(f"No se encontró el token {asset_id[:10]} en la lista del mercado {pregunta[:30]}")
                    cache.add(tx_hash)
                    continue

                # Obtener precios en vivo
                try:
                    outcome_prices = json.loads(market.get("outcomePrices", "[]"))
                except Exception:
                    outcome_prices = []
                if not outcome_prices or outcome_idx >= len(outcome_prices):
                    cache.add(tx_hash)
                    continue

                precio_token_actual = float(outcome_prices[outcome_idx])

                # Filtro de precio mínimo de entrada (Permitir cuotas desde 0.15 USDC)
                if precio_token_actual < min_precio_config:
                    log.info(f"⏭️ [{pregunta[:30]}] Filtro de precio mínimo: Entrada a {precio_token_actual:.3f} es menor a {min_precio_config} USDC. Omitiendo.")
                    cache.add(tx_hash)
                    continue

                # Filtro de precio máximo de entrada (Evitar contratos con pésima relación riesgo/beneficio)
                if precio_token_actual > max_precio_config:
                    log.info(f"⏭️ [{pregunta[:30]}] Filtro de precio máximo: Entrada a {precio_token_actual:.3f} es mayor a {max_precio_config} USDC. Omitiendo.")
                    cache.add(tx_hash)
                    continue

                # Filtro de liquidez mínima (Evitar mercados ilíquidos)
                volumen_m = float(market.get("volumeNum", 0))
                if volumen_m < min_volumen_config:
                    log.info(f"⏭️ [{pregunta[:30]}] Filtro de volumen mínimo: Volumen del mercado (${volumen_m:,.2f} USD) es menor a ${min_volumen_config:,.2f} USD. Omitiendo.")
                    cache.add(tx_hash)
                    continue

                # Comprobar el slippage dinámico proporcional
                desfase_precio = abs(precio_token_actual - target_price)
                pct_slippage = desfase_precio / max(0.01, target_price)
                if pct_slippage > max_slippage:
                    log.info(f"⏭️ [{pregunta[:30]}] Slippage excedido: trader={target_price:.3f} | actual={precio_token_actual:.3f} (desfase={pct_slippage:.1%} > {max_slippage:.1%})")
                    cache.add(tx_hash)
                    continue

                clob_book_info = None

                # ── EVALUACIÓN APERTURA 1: CARTERA PRINCIPAL MACRO ($1,000) ──
                if cupo > 0:
                    n_abiertas_wallet = len(df[(df["estado"] == "ABIERTA") & (df["target_wallet"] == wallet)]) if not df.empty else 0
                    n_abiertas_wallet += sum(1 for np in nuevas_posiciones if np.get("target_wallet") == wallet)
                    if n_abiertas_wallet < max_posiciones_por_wallet:
                        ya_abierta_macro = False
                        if not df.empty:
                            ya_abierta_macro = not df[(df["estado"] == "ABIERTA") & (df["token_id"] == asset_id)].empty
                        if not ya_abierta_macro and nuevas_posiciones:
                            ya_abierta_macro = any(np["token_id"] == asset_id for np in nuevas_posiciones)
                        
                        if not ya_abierta_macro:
                            monto_op = calcular_tamano_posicion_copy(
                                estado=estado,
                                precio_token=precio_token_actual,
                                slippage=pct_slippage,
                                max_slippage=max_slippage,
                                trade_whale=t,
                                config=config
                            )
                            min_requerido = float(config.get("min_capital_per_trade", 8.0))
                            if monto_op >= min_requerido and estado["capital_actual"] >= monto_op:
                                log.info(f"🎯 [MACRO $1000] COPIANDO COMPRA: {pregunta[:35]} | Outcome: {outcome_trader} | Precio: {precio_token_actual:.3f} | Monto: ${monto_op:.2f} | Wallet: {wallet[:10]}")
                                nueva_op = {
                                    "fecha_entrada": datetime.now().strftime("%Y-%m-%d"),
                                    "fecha_entrada_dt": datetime.now().strftime("%Y-%m-%d %H:%M"),
                                    "target_wallet": wallet,
                                    "market_id": market.get("id"),
                                    "condition_id": condition_id,
                                    "token_id": asset_id,
                                    "pregunta": pregunta[:70],
                                    "outcome": outcome_trader,
                                    "precio_token_entrada": precio_token_actual,
                                    "precio_actual": precio_token_actual,
                                    "precio_cierre": "",
                                    "pct_cambio": 0.0,
                                    "monto_usdc": monto_op,
                                    "estado": "ABIERTA",
                                    "fecha_cierre_real": "",
                                    "pnl_realizado": 0.0,
                                    "razon_cierre": "",
                                    "tx_hash": tx_hash
                                }
                                nuevas_posiciones.append(nueva_op)
                                estado["capital_actual"] = round(estado["capital_actual"] - monto_op, 2)
                                estado["capital_en_riesgo"] = round(estado["capital_en_riesgo"] + monto_op, 2)
                                cupo -= 1
                                if clob_book_info is None:
                                    clob_book_info = obtener_orderbook_clob(asset_id)
                                registrar_telemetria_clob(
                                    agente="MACRO",
                                    tx_hash=tx_hash,
                                    market_id=market.get("id"),
                                    condition_id=condition_id,
                                    token_id=asset_id,
                                    wallet=wallet,
                                    pregunta=pregunta,
                                    outcome=outcome_trader,
                                    target_price=target_price,
                                    precio_gamma=precio_token_actual,
                                    monto_usdc=monto_op,
                                    volume_num=volumen_m,
                                    book_info=clob_book_info
                                )
                            else:
                                log.warning(f"❌ [MACRO $1000] Saldo insuficiente (${estado['capital_actual']:.2f} < ${monto_op:.2f}) para abrir posición.")

                # ── EVALUACIÓN APERTURA 2: CARTERA ESPEJO MICRO ($70) ──
                n_abiertas_micro = len(micro["posiciones_abiertas"]) + len(nuevas_posiciones_micro)
                if n_abiertas_micro < max_posiciones_micro:
                    n_wallet_micro = sum(1 for p in micro["posiciones_abiertas"] if p.get("target_wallet") == wallet) + sum(1 for p in nuevas_posiciones_micro if p.get("target_wallet") == wallet)
                    if n_wallet_micro < max_pos_wallet_micro:
                        ya_abierta_micro = any(p.get("token_id") == asset_id for p in micro["posiciones_abiertas"]) or any(p.get("token_id") == asset_id for p in nuevas_posiciones_micro)
                        if not ya_abierta_micro:
                            monto_micro = calcular_tamano_posicion_micro(
                                micro=micro,
                                precio_token=precio_token_actual,
                                slippage=pct_slippage,
                                max_slippage=max_slippage,
                                trade_whale=t
                            )
                            min_req_micro = float(micro.get("min_capital_per_trade", 3.0))
                            if monto_micro >= min_req_micro and micro["capital_actual"] >= monto_micro:
                                log.info(f"💎 [MICRO $70] COPIANDO COMPRA: {pregunta[:35]} | Outcome: {outcome_trader} | Precio: {precio_token_actual:.3f} | Monto: ${monto_micro:.2f} | Cupo: {n_abiertas_micro+1}/{max_posiciones_micro}")
                                nueva_op_micro = {
                                    "fecha_entrada": datetime.now().strftime("%Y-%m-%d"),
                                    "fecha_entrada_dt": datetime.now().strftime("%Y-%m-%d %H:%M"),
                                    "target_wallet": wallet,
                                    "market_id": market.get("id"),
                                    "condition_id": condition_id,
                                    "token_id": asset_id,
                                    "pregunta": pregunta[:70],
                                    "outcome": outcome_trader,
                                    "precio_token_entrada": precio_token_actual,
                                    "precio_actual": precio_token_actual,
                                    "precio_cierre": "",
                                    "pct_cambio": 0.0,
                                    "monto_usdc": monto_micro,
                                    "estado": "ABIERTA",
                                    "fecha_cierre_real": "",
                                    "pnl_realizado": 0.0,
                                    "razon_cierre": "",
                                    "tx_hash": tx_hash
                                }
                                nuevas_posiciones_micro.append(nueva_op_micro)
                                micro["capital_actual"] = round(micro["capital_actual"] - monto_micro, 2)
                                micro["capital_en_riesgo"] = round(micro["capital_en_riesgo"] + monto_micro, 2)
                                if clob_book_info is None:
                                    clob_book_info = obtener_orderbook_clob(asset_id)
                                registrar_telemetria_clob(
                                    agente="MICRO",
                                    tx_hash=tx_hash,
                                    market_id=market.get("id"),
                                    condition_id=condition_id,
                                    token_id=asset_id,
                                    wallet=wallet,
                                    pregunta=pregunta,
                                    outcome=outcome_trader,
                                    target_price=target_price,
                                    precio_gamma=precio_token_actual,
                                    monto_usdc=monto_micro,
                                    volume_num=volumen_m,
                                    book_info=clob_book_info
                                )
                            else:
                                log.warning(f"❌ [MICRO $70] Saldo insuficiente (${micro['capital_actual']:.2f} < ${monto_micro:.2f}) para abrir posición.")

                cache.add(tx_hash)

            # B. VENDER (SELL)
            elif side == "SELL":
                precio_cierre = target_price
                market = market_cache.get(condition_id) or market_cache.get(asset_id)
                if not market:
                    market = obtener_datos_mercado(condition_id, token_id=asset_id)
                if market:
                    token_ids = json.loads(market.get("clobTokenIds", "[]"))
                    try:
                        outcome_prices = json.loads(market.get("outcomePrices", "[]"))
                        outcome_idx = token_ids.index(asset_id)
                        precio_cierre = float(outcome_prices[outcome_idx])
                    except:
                        precio_cierre = target_price

                # 1. Cerrar en Macro ($1,000) si la tiene abierta y pertenece a la MISMA ballena
                if not df.empty:
                    posiciones_a_cerrar = df[(df["estado"] == "ABIERTA") & (df["token_id"] == asset_id) & (df["target_wallet"] == wallet)]
                    for idx, pos in posiciones_a_cerrar.iterrows():
                        pte = float(pos["precio_token_entrada"])
                        pct = (precio_cierre - pte) / pte if pte > 0 else 0.0
                        pnl = round(float(pos["monto_usdc"]) * pct, 2)

                        df.loc[idx, "estado"] = "CERRADA"
                        df.loc[idx, "precio_cierre"] = precio_cierre
                        df.loc[idx, "pct_cambio"] = round(pct, 4)
                        df.loc[idx, "pnl_realizado"] = pnl
                        df.loc[idx, "razon_cierre"] = "TARGET_SELL"
                        df.loc[idx, "fecha_cierre_real"] = datetime.now().strftime("%Y-%m-%d %H:%M")

                        estado["capital_actual"] = round(estado["capital_actual"] + float(pos["monto_usdc"]) + pnl, 2)
                        estado["capital_en_riesgo"] = round(max(0.0, estado["capital_en_riesgo"] - float(pos["monto_usdc"])), 2)
                        
                        if pnl >= 0: estado["n_tp"] += 1
                        else: estado["n_sl"] += 1

                        log.info(f"🔒 [MACRO $1000] COPIANDO VENTA: {pos['pregunta'][:40]} | Outcome: {pos['outcome']} | Cierre: {precio_cierre:.3f} (PnL: ${pnl:+.2f})")

                # 2. Cerrar en Micro ($70) si la tiene abierta y pertenece a la MISMA ballena
                pos_micro_a_cerrar = [p for p in micro["posiciones_abiertas"] if p.get("token_id") == asset_id and p.get("target_wallet") == wallet]
                for pm in pos_micro_a_cerrar:
                    pte_m = float(pm["precio_token_entrada"])
                    pct_m = (precio_cierre - pte_m) / pte_m if pte_m > 0 else 0.0
                    pnl_m = round(float(pm["monto_usdc"]) * pct_m, 2)

                    pm["estado"] = "CERRADA"
                    pm["precio_cierre"] = precio_cierre
                    pm["pct_cambio"] = round(pct_m, 4)
                    pm["pnl_realizado"] = pnl_m
                    pm["razon_cierre"] = "TARGET_SELL"
                    pm["fecha_cierre_real"] = datetime.now().strftime("%Y-%m-%d %H:%M")

                    micro["capital_actual"] = round(micro["capital_actual"] + float(pm["monto_usdc"]) + pnl_m, 2)
                    micro["capital_en_riesgo"] = round(max(0.0, micro["capital_en_riesgo"] - float(pm["monto_usdc"])), 2)

                    if pnl_m >= 0: micro["n_tp"] += 1
                    else: micro["n_sl"] += 1

                    micro["historial_cerradas"].append(pm)
                    log.info(f"💎 [MICRO $70] TARGET_SELL: {pm['pregunta'][:35]} | Outcome: {pm['outcome']} | Cierre: {precio_cierre:.3f} (PnL: ${pnl_m:+.2f})")

                if pos_micro_a_cerrar:
                    micro["posiciones_abiertas"] = [p for p in micro["posiciones_abiertas"] if not (p.get("token_id") == asset_id and p.get("target_wallet") == wallet)]

                cache.add(tx_hash)

    # 3. Guardar las nuevas posiciones abiertas (Macro y Micro)
    if nuevas_posiciones:
        df_n = pd.DataFrame(nuevas_posiciones)
        df = pd.concat([df, df_n], ignore_index=True) if not df.empty else df_n
    if nuevas_posiciones_micro:
        micro["posiciones_abiertas"].extend(nuevas_posiciones_micro)
        
    # 4. Actualizar precios de posiciones abiertas y sincronización Failsafe
    if not df.empty:
        abiertas = df[df["estado"] == "ABIERTA"]
        for idx, pos in abiertas.iterrows():
            asset_id = str(pos["token_id"])
            wallet_objetivo = str(pos["target_wallet"])
            cond_id = str(pos["condition_id"])
            m_id = str(pos["market_id"])

            # A. Obtener precio actual del mercado
            market = obtener_datos_mercado_por_id(m_id)
            if not market:
                market = obtener_datos_mercado(cond_id)
            if not market:
                continue

            token_ids = json.loads(market.get("clobTokenIds", "[]"))
            try:
                outcome_prices = json.loads(market.get("outcomePrices", "[]"))
                outcome_idx = token_ids.index(asset_id)
                precio_actual = float(outcome_prices[outcome_idx])
            except:
                precio_actual = float(pos["precio_actual"])

            df.loc[idx, "precio_actual"] = precio_actual



            pte = float(pos["precio_token_entrada"])
            pct = (precio_actual - pte) / pte if pte > 0 else 0.0

            # B. Control de riesgo y salidas automáticas (Stop Loss / Take Profit)
            COPY_TP = float(config.get("take_profit_pct", 0.60))  # +60% Take Profit
            COPY_SL = float(config.get("stop_loss_pct", -0.50))   # -50% Stop Loss (evita liquidaciones prematuras por volatilidad deportiva)
            razon = None

            if pct >= COPY_TP:
                razon = "TAKE_PROFIT"
            elif pct <= COPY_SL:
                razon = "STOP_LOSS"
            else:
                # C. VALIDACIÓN FAILSAFE: Comprobar si el trader aún mantiene la posición (con caché)
                if wallet_objetivo in wallet_positions_cache:
                    active_assets_target = wallet_positions_cache[wallet_objetivo]
                else:
                    positions_trader = obtener_posiciones_usuario(wallet_objetivo)
                    active_assets_target = _extraer_activos_cartera(positions_trader)
                    wallet_positions_cache[wallet_objetivo] = active_assets_target

                mantiene_posicion = asset_id in active_assets_target

                # Si el mercado está cerrado o resuelto
                mercado_resuelto = market.get("closed") or not market.get("active")
                if mercado_resuelto:
                    razon = "RESOLVED_EXIT"
                elif not mantiene_posicion:
                    razon = "FAILSAFE_SYNC_EXIT"

            if razon:
                precio_cierre = precio_actual
                pnl = round(float(pos["monto_usdc"]) * pct, 2)

                df.loc[idx, "estado"] = "CERRADA"
                df.loc[idx, "precio_cierre"] = precio_cierre
                df.loc[idx, "pct_cambio"] = round(pct, 4)
                df.loc[idx, "pnl_realizado"] = pnl
                df.loc[idx, "razon_cierre"] = razon
                df.loc[idx, "fecha_cierre_real"] = datetime.now().strftime("%Y-%m-%d %H:%M")

                estado["capital_actual"] = round(estado["capital_actual"] + float(pos["monto_usdc"]) + pnl, 2)
                estado["capital_en_riesgo"] = round(max(0.0, estado["capital_en_riesgo"] - float(pos["monto_usdc"])), 2)

                if pnl >= 0: estado["n_tp"] += 1
                else: estado["n_sl"] += 1

                log.info(f"🔒 [{razon}] Salida: {pos['pregunta'][:40]} | Retorno: {pct:+.1%} | Cierre: {precio_cierre:.3f} (PnL: ${pnl:+.2f})")

    # 4b. Actualizar precios de posiciones abiertas y sincronización Failsafe para Micro ($70)
    if micro.get("posiciones_abiertas"):
        pos_abiertas_micro_restantes = []
        for pm in micro["posiciones_abiertas"]:
            asset_id_m = str(pm["token_id"])
            wallet_obj_m = str(pm["target_wallet"])
            cond_id_m = str(pm["condition_id"])
            m_id_m = str(pm.get("market_id", ""))

            market_m = market_cache.get(cond_id_m) or market_cache.get(asset_id_m)
            if not market_m:
                market_m = obtener_datos_mercado_por_id(m_id_m)
                if not market_m:
                    market_m = obtener_datos_mercado(cond_id_m)

            precio_actual_m = float(pm.get("precio_actual", pm["precio_token_entrada"]))
            if market_m:
                try:
                    token_ids_m = json.loads(market_m.get("clobTokenIds", "[]"))
                    outcome_prices_m = json.loads(market_m.get("outcomePrices", "[]"))
                    outcome_idx_m = token_ids_m.index(asset_id_m)
                    precio_actual_m = float(outcome_prices_m[outcome_idx_m])
                except Exception:
                    pass

            pm["precio_actual"] = precio_actual_m
            pte_m = float(pm["precio_token_entrada"])
            pct_m = (precio_actual_m - pte_m) / pte_m if pte_m > 0 else 0.0

            MICRO_TP = float(micro.get("take_profit_pct", 0.60))
            MICRO_SL = float(micro.get("stop_loss_pct", -0.50))
            razon_m = None

            if pct_m >= MICRO_TP:
                razon_m = "TAKE_PROFIT"
            elif pct_m <= MICRO_SL:
                razon_m = "STOP_LOSS"
            else:
                if wallet_obj_m in wallet_positions_cache:
                    active_assets_target_m = wallet_positions_cache[wallet_obj_m]
                else:
                    positions_trader_m = obtener_posiciones_usuario(wallet_obj_m)
                    active_assets_target_m = _extraer_activos_cartera(positions_trader_m)
                    wallet_positions_cache[wallet_obj_m] = active_assets_target_m

                mantiene_m = asset_id_m in active_assets_target_m
                mercado_resuelto_m = (market_m.get("closed") or not market_m.get("active")) if market_m else False

                if mercado_resuelto_m:
                    razon_m = "RESOLVED_EXIT"
                elif not mantiene_m:
                    razon_m = "FAILSAFE_SYNC_EXIT"

            if razon_m:
                precio_cierre_m = precio_actual_m
                pnl_m = round(float(pm["monto_usdc"]) * pct_m, 2)
                pm["estado"] = "CERRADA"
                pm["precio_cierre"] = precio_cierre_m
                pm["pct_cambio"] = round(pct_m, 4)
                pm["pnl_realizado"] = pnl_m
                pm["razon_cierre"] = razon_m
                pm["fecha_cierre_real"] = datetime.now().strftime("%Y-%m-%d %H:%M")

                micro["capital_actual"] = round(micro["capital_actual"] + float(pm["monto_usdc"]) + pnl_m, 2)
                micro["capital_en_riesgo"] = round(max(0.0, micro["capital_en_riesgo"] - float(pm["monto_usdc"])), 2)

                if pnl_m >= 0: micro["n_tp"] += 1
                else: micro["n_sl"] += 1

                micro["historial_cerradas"].append(pm)
                log.info(f"💎 [MICRO $70] [{razon_m}] Salida: {pm['pregunta'][:35]} | Retorno: {pct_m:+.1%} | Cierre: {precio_cierre_m:.3f} (PnL: ${pnl_m:+.2f})")
            else:
                pos_abiertas_micro_restantes.append(pm)

        micro["posiciones_abiertas"] = pos_abiertas_micro_restantes

    # 5. Guardar estado general
    estado["n_ciclos"] += 1
    estado["ultima_corrida"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    
    guardar_estado(estado)
    guardar_libro(df)
    guardar_cache(cache)

    log.info(f"🏁 FIN DEL CICLO DE COPY-TRADING #{estado['n_ciclos']} | Nuevas: {len(nuevas_posiciones)}")
    log.info("="*55)

if __name__ == "__main__":
    import asyncio
    asyncio.run(procesar_copy_trading())

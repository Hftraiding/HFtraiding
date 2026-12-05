
import streamlit as st
import pandas as pd
import numpy as np
import requests
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from streamlit_autorefresh import st_autorefresh
from alpaca.data.historical import StockHistoricalDataClient, OptionHistoricalDataClient
from alpaca.data.requests import StockBarsRequest, OptionChainRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
from alpaca.data.enums import DataFeed

st.set_page_config(page_title="HFtraider Institucional v5.0", page_icon="🛡️", layout="centered")
st.markdown("<style>.stButton>button { width: 100%; height: 3.2em; font-size: 18px; font-weight: bold; border-radius: 10px; }</style>", unsafe_allow_html=True)

st.title("🛡️ Analista HFtraider v5.0")
st.caption("Bloques + VWAP + ATR + Escudo Spread 10% + Corte 0DTE 12:30 PM NY")

API_KEY = st.secrets["API_KEY"].strip()
SECRET_KEY = st.secrets["SECRET_KEY"].strip()
TELEGRAM_TOKEN = st.secrets["TELEGRAM_TOKEN"].strip()
CHAT_ID = str(st.secrets["CHAT_ID"]).strip()

BLOQUES = {
    "Semiconductores": {"guia": "QQQ", "tickers": ["NVDA", "AMD"]},
    "Megacaps Tech": {"guia": "QQQ", "tickers": ["AAPL", "MSFT", "GOOG", "META", "AMZN"]},
    "Consumo e Innovacion": {"guia": "QQQ", "tickers": ["TSLA", "SPCX"]},
    "Entretenimiento": {"guia": "SPY", "tickers": ["NFLX", "DIS"]},
    "Biotecnologia": {"guia": "SPY", "tickers": ["MRNA"]}
}

TODOS_TICKERS = ["SPY", "QQQ", "TSLA", "NVDA", "AAPL", "AMD", "NFLX", "GOOG", "META", "MSFT", "AMZN", "MRNA", "DIS", "SPCX"]

if "alertas_enviadas" not in st.session_state:
    st.session_state.alertas_enviadas = set()

def enviar_telegram(texto):
    url = ''.join(['https://', 'api.telegram.org', '/bot', TELEGRAM_TOKEN, '/sendMessage'])
    requests.post(url, data={"chat_id": CHAT_ID, "text": texto, "parse_mode": "Markdown"})

def mercado_ny_abierto():
    ahora_ny = datetime.now(ZoneInfo("America/New_York"))
    es_dia_habil = ahora_ny.weekday() < 5
    minutos_dia = ahora_ny.hour * 60 + ahora_ny.minute
    en_horario = (9 * 60 + 30) <= minutos_dia <= (16 * 60)
    permitir_0dte = minutos_dia <= (12 * 60 + 30)
    return (es_dia_habil and en_horario), ahora_ny, permitir_0dte

def calcular_indicadores(df):
    df['SMA20'] = df['close'].rolling(20).mean()
    df['SMA40'] = df['close'].rolling(40).mean()
    df['SMA100'] = df['close'].rolling(100).mean()
    df['SMA200'] = df['close'].rolling(200).mean()
    std20 = df['close'].rolling(20).std()
    df['BB_Upper'] = df['SMA20'] + (2 * std20)
    df['BB_Lower'] = df['SMA20'] - (2 * std20)
    df['BB_Width'] = (df['BB_Upper'] - df['BB_Lower']) / df['SMA20']
    df['BB_Exp'] = (df['BB_Width'] - df['BB_Width'].shift(1)) / df['BB_Width'].shift(1) * 100
    df['Vol_Avg'] = df['volume'].rolling(20).mean()
    df['Max20'] = df['high'].rolling(20).max().shift(1)
    df['Min20'] = df['low'].rolling(20).min().shift(1)

    prev_close = df['close'].shift(1)
    tr = pd.concat([df['high'] - df['low'], (df['high'] - prev_close).abs(), (df['low'] - prev_close).abs()], axis=1).max(axis=1)
    df['ATR14'] = tr.rolling(14).mean()

    df['fecha_ny'] = pd.to_datetime(df['timestamp']).dt.tz_convert(ZoneInfo("America/New_York")).dt.date
    tp = (df['high'] + df['low'] + df['close']) / 3.0
    df['pv'] = tp * df['volume']
    df['VWAP'] = df.groupby('fecha_ny')['pv'].cumsum() / df.groupby('fecha_ny')['volume'].cumsum()
    return df

def detectar_barras(df15, df1h, df1d):
    u15, p15 = df15.iloc[-1], df15.iloc[-2]
    u1h, p1h = df1h.iloc[-1], df1h.iloc[-2]
    u1d, p1d = df1d.iloc[-1], df1d.iloc[-2]
    barras = []

    toca_piso_techo = (abs(u15['low'] - u15['Min20']) / u15['close'] < 0.003) or (abs(u15['high'] - u15['Max20']) / u15['close'] < 0.003)
    toca_pm_corta = (abs(u15['low'] - u15['SMA20']) / u15['close'] < 0.003) or (abs(u15['high'] - u15['SMA40']) / u15['close'] < 0.003)
    if toca_piso_techo or toca_pm_corta:
        barras.append("AC 1 Azul Rey (Piso/Techo o PM20/40)")

    ruptura_canal = (u15['close'] > u15['Max20']) or (u15['close'] < u15['Min20'])
    falso_romp = (u15['high'] > u15['Max20'] and u15['close'] < u15['Max20']) or (u15['low'] < u15['Min20'] and u15['close'] > u15['Min20'])
    if falso_romp:
        barras.append("AC 2 Cian (Falso Rompimiento)")
    elif ruptura_canal:
        barras.append("AC 2 Cian (Ruptura Canal)")

    gap_alcista = (u1d['open'] - p1d['close']) / p1d['close'] > 0.012
    toca_inst = False
    for sma in ['SMA100', 'SMA200']:
        if pd.notna(u1h[sma]) and abs(u1h['close'] - u1h[sma]) / u1h['close'] < 0.004:
            toca_inst = True
    if gap_alcista or toca_inst:
        barras.append("AC 3 Amarillo (Gap / PM100-200)")

    cuerpo = abs(u15['close'] - u15['open'])
    mecha_inf = min(u15['open'], u15['close']) - u15['low']
    es_hanger = (mecha_inf > 2 * cuerpo) and (u15['high'] - max(u15['open'], u15['close']) < cuerpo * 0.5) and (u15['close'] > u15['SMA20'])
    if (u1h['close'] < u1h['SMA20'] and u1h['close'] < u1h['SMA40']) or es_hanger:
        barras.append("AC 4 Rojo (Estructura Bajista / Hanger)")

    if u15['low'] <= u15['SMA20'] and u15['close'] > u15['SMA20'] and u15['close'] > u15['open']:
        barras.append("JS 1 Verde (Rebote SMA20)")

    if u15['close'] > u15['BB_Upper'] or u15['close'] < u15['BB_Lower'] or u15['open'] > u15['BB_Upper'] or u15['open'] < u15['BB_Lower']:
        barras.append("JS 2 Amarillo (Fuera de Bollinger)")

    dist_sma20 = abs(u15['close'] - u15['SMA20']) / u15['SMA20']
    if dist_sma20 > 0.015:
        barras.append("JS 3 Rosa (Efecto Iman)")
    elif pd.notna(u1h['SMA100']) and (max(u1h['SMA20'], u1h['SMA40'], u1h['SMA100']) - min(u1h['SMA20'], u1h['SMA40'], u1h['SMA100'])) / u1h['close'] < 0.006:
        barras.append("JS 3 Rosa (Lateral Medias Enredadas)")

    cruce_15 = (p15['close'] < p15['SMA20'] and u15['close'] > u15['SMA20']) or (p15['close'] > p15['SMA20'] and u15['close'] < u15['SMA20'])
    cruce_1h = (p1h['close'] < p1h['SMA20'] and u1h['close'] > u1h['SMA20']) or (p1h['close'] > p1h['SMA20'] and u1h['close'] < u1h['SMA20'])
    if cruce_15 or cruce_1h:
        barras.append("JS 4 Fucsia (Cruce SMA20)")

    if u15['BB_Exp'] > 20 and u15['volume'] > u15['Vol_Avg']:
        barras.append("JS 5 Blanco (BB Exp > 20% + Vol)")

    return barras

def buscar_contratos(opt_client, sym, direccion, permitir_0dte):
    hoy_str = datetime.now(ZoneInfo("America/New_York")).strftime("%y%m%d")
    contrato_0dte = "Bloqueado (>12:30 PM NY - Alto Theta)" if not permitir_0dte else "Sin 0DTE liquido (Spread <= 10%)"
    contrato_semanal = "Buscar en IBKR (0.30-1.50, Spread <= 10%)"
    encontro_0dte = not permitir_0dte
    encontro_sem = False

    try:
        chain = opt_client.get_option_chain(OptionChainRequest(underlying_symbol=sym, type=direccion))
        for contrato_sym in sorted(chain.keys()):
            snap = chain[contrato_sym]
            if snap.latest_quote:
                bid = snap.latest_quote.bid_price
                ask = snap.latest_quote.ask_price
                if bid and ask and 0.30 <= ask <= 1.50:
                    spread = round(ask - bid, 2)
                    spread_pct = (spread / ask) * 100
                    if 0 < spread_pct <= 10.0:
                        sl_prima = round(ask * 0.75, 2)
                        tp_prima = round(ask * 1.45, 2)
                        fecha_contrato = contrato_sym[len(sym):len(sym)+6]
                        texto = f"{contrato_sym} - Ask: {ask} USD (Spread {round(spread_pct, 1)}%) - SL Prima: {sl_prima} - TP Prima: {tp_prima}"
                        if fecha_contrato == hoy_str and not encontro_0dte:
                            contrato_0dte = texto
                            encontro_0dte = True
                        elif fecha_contrato > hoy_str and not encontro_sem:
                            contrato_semanal = texto
                            encontro_sem = True
            if encontro_0dte and encontro_sem:
                break
    except Exception:
        pass
    return contrato_0dte, contrato_semanal
def obtener_bloque(sym):
    for nombre, info in BLOQUES.items():
        if sym in info["tickers"]:
            return nombre, info["guia"], info["tickers"]
    return "General", "SPY", [sym]

def escanear(es_automatico=False, permitir_0dte=True):
    stock_client = StockHistoricalDataClient(API_KEY, SECRET_KEY)
    opt_client = OptionHistoricalDataClient(API_KEY, SECRET_KEY)
    inicio_15 = datetime.now(timezone.utc) - timedelta(days=10)
    inicio_1h = datetime.now(timezone.utc) - timedelta(days=45)
    inicio_1d = datetime.now(timezone.utc) - timedelta(days=120)

    datos_15 = {}
    datos_1h = {}
    datos_1d = {}

    for sym in TODOS_TICKERS:
        try:
            df15 = stock_client.get_stock_bars(StockBarsRequest(symbol_or_symbols=sym, timeframe=TimeFrame(15, TimeFrameUnit.Minute), start=inicio_15, feed=DataFeed.IEX)).df.reset_index()
            df1h = stock_client.get_stock_bars(StockBarsRequest(symbol_or_symbols=sym, timeframe=TimeFrame(1, TimeFrameUnit.Hour), start=inicio_1h, feed=DataFeed.IEX)).df.reset_index()
            df1d = stock_client.get_stock_bars(StockBarsRequest(symbol_or_symbols=sym, timeframe=TimeFrame(1, TimeFrameUnit.Day), start=inicio_1d, feed=DataFeed.IEX)).df.reset_index()
            if len(df15) >= 25 and len(df1h) >= 25 and len(df1d) >= 15:
                datos_15[sym] = calcular_indicadores(df15)
                datos_1h[sym] = calcular_indicadores(df1h)
                datos_1d[sym] = calcular_indicadores(df1d)
        except Exception:
            continue

    sesgo_guia = {}
    resumen_guias = []
    for idx in ["SPY", "QQQ"]:
        if idx in datos_15:
            u = datos_15[idx].iloc[-1]
            if u['close'] > u['SMA20'] and u['close'] > u['VWAP']:
                sesgo_guia[idx] = "ALCISTA"
                resumen_guias.append(f"🟢 {idx}: ALCISTA ({round(u['close'], 2)})")
            elif u['close'] < u['SMA20'] and u['close'] < u['VWAP']:
                sesgo_guia[idx] = "BAJISTA"
                resumen_guias.append(f"🔴 {idx}: BAJISTA ({round(u['close'], 2)})")
            else:
                sesgo_guia[idx] = "LATERAL"
                resumen_guias.append(f"🟡 {idx}: LATERAL ({round(u['close'], 2)})")

    if resumen_guias:
        st.info("**Índices Guía (SMA20 + VWAP 15m):** " + "  /  ".join(resumen_guias))

    bloques_usados = set()
    encontrados = 0

    for sym in [t for t in TODOS_TICKERS if t not in ["SPY", "QQQ"]]:
        if sym not in datos_15:
            continue

        df15, df1h, df1d = datos_15[sym], datos_1h[sym], datos_1d[sym]
        u15, p15 = df15.iloc[-1], df15.iloc[-2]
        u1h = df1h.iloc[-1]
        u1d = df1d.iloc[-1]
        barras = detectar_barras(df15, df1h, df1d)

        # Filtro 3: Agotamiento de ATR Diario (Max 85% consumido)
        atr_diario = u1d['ATR14'] if pd.notna(u1d['ATR14']) and u1d['ATR14'] > 0 else (u1d['high'] - u1d['low'])
        rango_hoy = u1d['high'] - u1d['low']
        pct_atr_usado = (rango_hoy / atr_diario) * 100 if atr_diario > 0 else 0
        if pct_atr_usado > 85.0:
            continue

        hora_ny = pd.to_datetime(u15['timestamp']).tz_convert(ZoneInfo("America/New_York"))
        es_apertura_15m = (hora_ny.hour == 9 and hora_ny.minute in (30, 45))
        alta_volatilidad = (u15['BB_Exp'] > 15) or (u15['volume'] > u15['Vol_Avg'] * 1.3)
        sale_bb_arriba = (u15['close'] > u15['BB_Upper']) or (u15['high'] > u15['BB_Upper'] and u15['close'] > u15['open'])
        sale_bb_abajo = (u15['close'] < u15['BB_Lower']) or (u15['low'] < u15['BB_Lower'] and u15['close'] < u15['open'])

        rango_1h = u1h['high'] - u1h['low']
        cuerpo_1h = abs(u1h['close'] - u1h['open'])
        solida_1h = (rango_1h > 0) and (cuerpo_1h / rango_1h >= 0.65)
        opcion_a_call = solida_1h and (u1h['close'] > u1h['open']) and (u1h['close'] > u1h['SMA20']) and (u1h['open'] <= u1h['SMA20'] * 1.003)
        opcion_a_put = solida_1h and (u1h['close'] < u1h['open']) and (u1h['close'] < u1h['SMA20']) and (u1h['open'] >= u1h['SMA20'] * 0.997)

        cerca_sma = abs(p15['close'] - p15['SMA20']) / p15['SMA20'] < 0.004
        env_alcista = (u15['close'] > u15['open']) and (u15['close'] > p15['open']) and (u15['open'] <= p15['close'])
        env_bajista = (u15['close'] < u15['open']) and (u15['close'] < p15['open']) and (u15['open'] >= p15['close'])
        opcion_b_call = cerca_sma and env_alcista and (u1h['close'] > u1h['SMA20'])
        opcion_b_put = cerca_sma and env_bajista and (u1h['close'] < u1h['SMA20'])

        gatillo = None
        direccion = None
        if es_apertura_15m and alta_volatilidad and sale_bb_arriba:
            gatillo, direccion = "APERTURA 15M BOLLINGER (CALL)", "call"
        elif es_apertura_15m and alta_volatilidad and sale_bb_abajo:
            gatillo, direccion = "APERTURA 15M BOLLINGER (PUT)", "put"
        elif opcion_b_call:
            gatillo, direccion = "OPCION B (CALL)", "call"
        elif opcion_b_put:
            gatillo, direccion = "OPCION B (PUT)", "put"
        elif opcion_a_call:
            gatillo, direccion = "OPCION A (CALL - Vela 1h)", "call"
        elif opcion_a_put:
            gatillo, direccion = "OPCION A (PUT - Vela 1h)", "put"

        if gatillo:
            nombre_bloque, guia, pares = obtener_bloque(sym)
            estado_guia = sesgo_guia.get(guia, "LATERAL")
            vwap_ok = (u15['close'] > u15['VWAP']) if direccion == "call" else (u15['close'] < u15['VWAP'])
            bloque_ok = (estado_guia == "ALCISTA") if direccion == "call" else (estado_guia == "BAJISTA")

            if not (vwap_ok and bloque_ok):
                continue

            # Filtro 5: Regla de 1 Bala por Bloque Sectorial
            nota_bloque = "Bloque Disponible (1ra Bala)"
            if nombre_bloque in bloques_usados:
                nota_bloque = "⚠️ ALERTA DUPLICADA EN BLOQUE (No duplicar riesgo)"
            bloques_usados.add(nombre_bloque)

            alineados = 0
            total_pares = 0
            for p in pares:
                if p in datos_15:
                    total_pares += 1
                    up = datos_15[p].iloc[-1]
                    if (direccion == "call" and up['close'] > up['SMA20']) or (direccion == "put" and up['close'] < up['SMA20']):
                        alineados += 1

            # Filtro 4: Stop Loss y Take Profit Dinamicos por ATR de 15m
            atr15 = u15['ATR14'] if pd.notna(u15['ATR14']) and u15['ATR14'] > 0 else (u15['close'] * 0.005)
            if direccion == "call":
                sl = round(min(u15['SMA20'], u15['close'] - atr15), 2)
                tp1 = round(u15['close'] + (atr15 * 1.5), 2)
                tp2 = round(u15['close'] + (atr15 * 2.5), 2)
            else:
                sl = round(max(u15['SMA20'], u15['close'] + atr15), 2)
                tp1 = round(u15['close'] - (atr15 * 1.5), 2)
                tp2 = round(u15['close'] - (atr15 * 2.5), 2)

            encontrados += 1
            c_0dte, c_sem = buscar_contratos(opt_client, sym, direccion, permitir_0dte)
            barras_txt = ", ".join(barras) if barras else "Estructura Limpia"

            with st.container(border=True):
                st.subheader(f"🚨 {sym} - {gatillo}")
                st.write(f"**Bloque:** {nombre_bloque} ({alineados}/{total_pares} con {guia} {estado_guia}) - *{nota_bloque}*")
                st.write(f"**Precio:** {round(u15['close'], 2)} USD - **VWAP:** {round(u15['VWAP'], 2)} USD - **ATR Usado:** {round(pct_atr_usado, 0)}%")
                st.write(f"**Barras Activas:** {barras_txt}")
                st.write(f"**SL Gráfico:** {sl} - **TP1:** {tp1} - **TP2:** {tp2} USD")
                st.info(f"⚡ **0DTE (Hoy):** {c_0dte}")
                st.success(f"📅 **Semanal:** {c_sem}")

            clave_alerta = f"{sym}_{gatillo}_{u15['timestamp']}"
            if (not es_automatico) or (clave_alerta not in st.session_state.alertas_enviadas):
                st.session_state.alertas_enviadas.add(clave_alerta)
                msg = (
                    f"🛡️ *HFtraider v5.0 | {gatillo} - {sym}*\n"
                    f"• Bloque: *{nombre_bloque}* ({alineados}/{total_pares} con {guia}) - {nota_bloque}\n"
                    f"• Precio: *{round(u15['close'], 2)} USD* (VWAP: {round(u15['VWAP'], 2)}) - ATR: {round(pct_atr_usado, 0)}%\n"
                    f"• Barras: *{barras_txt}*\n"
                    f"• SL: *{sl}* - TP1: *{tp1}* - TP2: *{tp2} USD*\n"
                    f"⚡ *0DTE:* `{c_0dte}`\n"
                    f"📅 *Semanal:* `{c_sem}`"
                )
                enviar_telegram(msg)

    if encontrados == 0:
        st.info("⏳ Sin gatillos que pasen los 5 filtros institucionales ahora. Mantenerse 100% líquido.")

abierto, ahora_ny, permitir_0dte = mercado_ny_abierto()
hora_str = ahora_ny.strftime("%I:%M %p NY")

modo_auto = st.toggle("🤖 Modo Automático Institucional (9:30 AM - 4:00 PM NY)", value=True)

if modo_auto:
    st_autorefresh(interval=900000, key="auto_escaner_ny_v5")
    if abierto:
        estado_0dte = "0DTE Activo (<12:30 PM)" if permitir_0dte else "Solo Semanales (>12:30 PM)"
        st.success(f"🟢 Mercado NY ABIERTO ({hora_str}) - {estado_0dte}")
        escanear(es_automatico=True, permitir_0dte=permitir_0dte)
    else:
        st.warning(f"🔴 Mercado NY CERRADO ({hora_str}) - En espera de apertura 9:30 AM NY.")

if st.button("🛡️ ESCANEAR CON FILTROS DE RIESGO"):
    escanear(es_automatico=False, permitir_0dte=permitir_0dte)


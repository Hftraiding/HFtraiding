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

st.set_page_config(page_title="HFtraider Auto Scanner", page_icon="🤖", layout="centered")
st.markdown("<style>.stButton>button { width: 100%; height: 3.2em; font-size: 18px; font-weight: bold; border-radius: 10px; }</style>", unsafe_allow_html=True)

st.title("🤖 Analista HFtraider")
st.caption("Alertas Automáticas 9:30 AM - 4:00 PM NY - Presupuesto 30-150 USD")

API_KEY = st.secrets["API_KEY"].strip()
SECRET_KEY = st.secrets["SECRET_KEY"].strip()
TELEGRAM_TOKEN = st.secrets["TELEGRAM_TOKEN"].strip()
CHAT_ID = str(st.secrets["CHAT_ID"]).strip()

TICKERS = ["TSLA", "NVDA", "AAPL", "AMD", "NFLX", "GOOG", "META", "MSFT", "AMZN", "MRNA", "DIS", "SPY", "QQQ"]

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
    return (es_dia_habil and en_horario), ahora_ny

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

def buscar_contratos(opt_client, sym, direccion):
    hoy_str = datetime.now(ZoneInfo("America/New_York")).strftime("%y%m%d")
    contrato_0dte = "Sin 0DTE hoy en 30-150 USD"
    contrato_semanal = "Buscar en IBKR (0.30-1.50)"
    encontro_0dte = False
    encontro_sem = False

    try:
        chain = opt_client.get_option_chain(OptionChainRequest(underlying_symbol=sym, type=direccion))
        for contrato_sym in sorted(chain.keys()):
            snap = chain[contrato_sym]
            if snap.latest_quote:
                bid = snap.latest_quote.bid_price
                ask = snap.latest_quote.ask_price
                spread = round(ask - bid, 2)
                if 0.30 <= ask <= 1.50 and 0 < spread <= 0.08:
                    fecha_contrato = contrato_sym[len(sym):len(sym)+6]
                    texto = f"{contrato_sym} - Ask: {ask} USD (Spread: {spread})"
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
def escanear(es_automatico=False):
    stock_client = StockHistoricalDataClient(API_KEY, SECRET_KEY)
    opt_client = OptionHistoricalDataClient(API_KEY, SECRET_KEY)
    inicio_15 = datetime.now(timezone.utc) - timedelta(days=10)
    inicio_1h = datetime.now(timezone.utc) - timedelta(days=45)
    inicio_1d = datetime.now(timezone.utc) - timedelta(days=120)
    encontrados = 0

    for sym in TICKERS:
        try:
            df15 = stock_client.get_stock_bars(StockBarsRequest(symbol_or_symbols=sym, timeframe=TimeFrame(15, TimeFrameUnit.Minute), start=inicio_15, feed=DataFeed.IEX)).df.reset_index()
            df1h = stock_client.get_stock_bars(StockBarsRequest(symbol_or_symbols=sym, timeframe=TimeFrame(1, TimeFrameUnit.Hour), start=inicio_1h, feed=DataFeed.IEX)).df.reset_index()
            df1d = stock_client.get_stock_bars(StockBarsRequest(symbol_or_symbols=sym, timeframe=TimeFrame(1, TimeFrameUnit.Day), start=inicio_1d, feed=DataFeed.IEX)).df.reset_index()

            if len(df15) < 25 or len(df1h) < 25 or len(df1d) < 5:
                continue

            df15 = calcular_indicadores(df15)
            df1h = calcular_indicadores(df1h)
            df1d = calcular_indicadores(df1d)

            u15, p15 = df15.iloc[-1], df15.iloc[-2]
            u1h = df1h.iloc[-1]
            barras = detectar_barras(df15, df1h, df1d)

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
                encontrados += 1
                c_0dte, c_sem = buscar_contratos(opt_client, sym, direccion)
                sl = round(u15['SMA20'] * (0.995 if direccion == "call" else 1.005), 2)
                tp1 = round(u15['close'] * (1.012 if direccion == "call" else 0.988), 2)
                tp2 = round(u15['close'] * (1.022 if direccion == "call" else 0.978), 2)
                barras_txt = ", ".join(barras) if barras else "Estructura Limpia"

                with st.container(border=True):
                    st.subheader(f"🚨 {sym} - {gatillo}")
                    st.write(f"**Precio:** {round(u15['close'], 2)} USD - **BB Exp:** {round(u15['BB_Exp'], 1)}%")
                    st.write(f"**Barras Activas:** {barras_txt}")
                    st.write(f"**SL:** {sl} - **TP1:** {tp1} - **TP2:** {tp2} USD")
                    st.info(f"⚡ **0DTE (Hoy):** {c_0dte}")
                    st.success(f"📅 **Semanal:** {c_sem}")

                clave_alerta = f"{sym}_{gatillo}_{u15['timestamp']}"
                if (not es_automatico) or (clave_alerta not in st.session_state.alertas_enviadas):
                    st.session_state.alertas_enviadas.add(clave_alerta)
                    msg = (
                        f"🤖 *HFtraider | {gatillo} - {sym}*\n"
                        f"• Precio: *{round(u15['close'], 2)} USD*\n"
                        f"• Barras: *{barras_txt}*\n"
                        f"• SL: *{sl}* - TP1: *{tp1}* - TP2: *{tp2} USD*\n"
                        f"⚡ *0DTE Hoy:* `{c_0dte}`\n"
                        f"📅 *Semanal:* `{c_sem}`"
                    )
                    enviar_telegram(msg)
        except Exception as e:
            st.warning(f"Error leyendo {sym}: {e}")

    if encontrados == 0:
        st.info("⏳ Sin gatillos limpios por Opción A, B o Apertura Bollinger ahora. Mantenerse 100% líquido.")

abierto, ahora_ny = mercado_ny_abierto()
hora_str = ahora_ny.strftime("%I:%M %p NY")

modo_auto = st.toggle("🤖 Modo Automático (9:30 AM - 4:00 PM NY cada 15 min)", value=True)

if modo_auto:
    st_autorefresh(interval=900000, key="auto_escaner_ny")
    if abierto:
        st.success(f"🟢 Mercado NY ABIERTO ({hora_str}) - Escaneo automático activo.")
        escanear(es_automatico=True)
    else:
        st.warning(f"🔴 Mercado NY CERRADO ({hora_str}) - En espera de apertura 9:30 AM NY.")

if st.button("🔍 ESCANEAR MIS GANADORAS AHORA"):
    escanear(es_automatico=False)


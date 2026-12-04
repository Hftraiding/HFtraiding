import streamlit as st
import pandas as pd
import requests
from datetime import datetime, timedelta
from alpaca.data.historical import StockHistoricalDataClient, OptionHistoricalDataClient
from alpaca.data.requests import StockBarsRequest, OptionChainRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

st.set_page_config(page_title="Cardona & JS Móvil", page_icon="📈", layout="centered")
st.markdown("<style>.stButton>button { width: 100%; height: 3.2em; font-size: 18px; font-weight: bold; border-radius: 10px; }</style>", unsafe_allow_html=True)

st.title("📱 Analista Cardona & JS")
st.caption("Sistema Unificado | Presupuesto: $30–$150 USD")

# --- REEMPLAZA AQUÍ CON TUS 4 DATOS (MANTÉN LAS COMILLAS) ---
API_KEY = ""import streamlit as st
import pandas as pd
import requests
from datetime import datetime, timedelta
from alpaca.data.historical import StockHistoricalDataClient, OptionHistoricalDataClient
from alpaca.data.requests import StockBarsRequest, OptionChainRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

st.set_page_config(page_title="Cardona & JS Móvil", page_icon="📈", layout="centered")
st.markdown("<style>.stButton>button { width: 100%; height: 3.2em; font-size: 18px; font-weight: bold; border-radius: 10px; }</style>", unsafe_allow_html=True)

st.title("📱 Analista Cardona & JS")
st.caption("Sistema Unificado | Presupuesto: $30–$150 USD")

# --- REEMPLAZA AQUÍ CON TUS 4 DATOS (MANTÉN LAS COMILLAS) ---
API_KEY = "PKSXF6IY2RWDB2XIZWHOMVQECZ"
SECRET_KEY = "8cdKVv1niS29tG5nKLATXterh9v1ELUjh3nRWGf8Guo"
TELEGRAM_TOKEN = "8786906101:AAGNBvtt6o8t54oStksQa_beCKkx64z9UwY"
CHAT_ID = "2018719316"
# -------------------------------------------------------------

TICKERS = ["TSLA", "NVDA", "AAPL", "AMD", "NFLX", "GOOG", "META", "MSFT", "AMZN", "SPY", "QQQ"]

def enviar_telegram(texto):
  url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage" 
    requests.post(url, data={"chat_id": CHAT_ID, "text": texto, "parse_mode": "Markdown"})

def calcular_indicadores(df):
    df['SMA20'] = df['close'].rolling(20).mean()
    df['SMA40'] = df['close'].rolling(40).mean()
    std20 = df['close'].rolling(20).std()
    df['BB_Upper'] = df['SMA20'] + (2 * std20)
    df['BB_Lower'] = df['SMA20'] - (2 * std20)
    df['BB_Width'] = (df['BB_Upper'] - df['BB_Lower']) / df['SMA20']
    df['BB_Exp'] = (df['BB_Width'] - df['BB_Width'].shift(1)) / df['BB_Width'].shift(1) * 100
    df['Vol_Avg'] = df['volume'].rolling(20).mean()
    return df

def buscar_contrato(opt_client, sym, direccion):
    try:
        chain = opt_client.get_option_chain(OptionChainRequest(underlying_symbol=sym, type=direccion))
        for contrato_sym, snap in chain.items():
            if snap.latest_quote:
                bid = snap.latest_quote.bid_price
                ask = snap.latest_quote.ask_price
                spread = round(ask - bid, 2)
                if 0.30 <= ask <= 1.50 and 0 < spread <= 0.08:
                    return f"{contrato_sym} | Ask: ${ask} (Spread: ${spread})"
    except Exception:
        pass
    return "Buscar en IBKR Mobile (Prima $0.30-$1.50)"

def escanear():
    stock_client = StockHistoricalDataClient(API_KEY, SECRET_KEY)
    opt_client = OptionHistoricalDataClient(API_KEY, SECRET_KEY)
    inicio = datetime.utcnow() - timedelta(days=10)
    encontrados = 0

    for sym in TICKERS:
        try:
            df15 = stock_client.get_stock_bars(StockBarsRequest(symbol_or_symbols=sym, timeframe=TimeFrame(15, TimeFrameUnit.Minute), start=inicio)).df.reset_index()
            df1h = stock_client.get_stock_bars(StockBarsRequest(symbol_or_symbols=sym, timeframe=TimeFrame(1, TimeFrameUnit.Hour), start=inicio)).df.reset_index()
            if len(df15) < 25 or len(df1h) < 25:
                continue

            df15 = calcular_indicadores(df15)
            df1h = calcular_indicadores(df1h)
            u15, p15, u1h = df15.iloc[-1], df15.iloc[-2], df1h.iloc[-1]

            barras = []
            if p15['close'] < p15['SMA20'] and u15['close'] > u15['SMA20']:
                barras.append("JS 4 Fucsia (Cruce Alcista)")
            elif p15['close'] > p15['SMA20'] and u15['close'] < u15['SMA20']:
                barras.append("JS 4 Fucsia (Cruce Bajista)")
            if u15['BB_Exp'] > 20 and u15['volume'] > u15['Vol_Avg']:
                barras.append("JS 5 Blanco (BB Exp > 20%)")
            if u1h['close'] < u1h['SMA20'] and u1h['close'] < u1h['SMA40']:
                barras.append("AC 4 Rojo (Bajista 1h)")

            cerca_sma = abs(p15['close'] - p15['SMA20']) / p15['SMA20'] < 0.004
            env_alcista = (u15['close'] > u15['open']) and (u15['close'] > p15['open'])
            env_bajista = (u15['close'] < u15['open']) and (u15['close'] < p15['open'])

            gatillo = None
            direccion = None
            if cerca_sma and env_alcista and u1h['close'] > u1h['SMA20']:
                gatillo = "OPCIÓN B (CALL)"
                direccion = "call"
            elif cerca_sma and env_bajista and u1h['close'] < u1h['SMA20']:
                gatillo = "OPCIÓN B (PUT)"
                direccion = "put"

            if gatillo:
                encontrados += 1
                contrato = buscar_contrato(opt_client, sym, direccion)
                sl = round(u15['SMA20'] * (0.995 if direccion == "call" else 1.005), 2)
                tp = round(u15['close'] * (1.012 if direccion == "call" else 0.988), 2)

                with st.container(border=True):
                    st.subheader(f"🚨 {sym} — {gatillo}")
                    st.write(f"**Precio:** ${round(u15['close'], 2)} | **Barras:** {', '.join(barras) if barras else 'AC 1 / JS 1'}")
                    st.write(f"**Stop Loss:** ${sl} | **Take Profit 1:** ${tp}")
                    st.success(f"**Contrato:** {contrato}")

                msg = (
                    f"🚨 *{gatillo} — {sym}*\n"
                    f"• Precio: *${round(u15['close'], 2)}*\n"
                    f"• SL: *${sl}* | TP1: *${tp}*\n"
                    f"• Contrato ($30-$150): `{contrato}`"
                )
                enviar_telegram(msg)
        except Exception as e:
            st.warning(f"Error leyendo {sym}: {e}")

    if encontrados == 0:
        st.info("⏳ Sin gatillos limpios por Opción A o B ahora. Mantenerse 100% líquido.")

if st.button("🔍 ESCANEAR MIS GANADORAS"):
    escanear()

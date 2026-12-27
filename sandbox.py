import os
import re
import json
import ast
import gzip
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
import gspread
import numpy as np
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from datetime import datetime, timedelta

# Gemini 使用 REST API 呼叫，因此不需要額外安裝 google-generativeai 套件。
# 金鑰請放在 Streamlit Secrets：GEMINI_API_KEY = "你的金鑰"

# ==========================================
# 1. 網頁基本設定與隱藏 Streamlit 原生外框
# ==========================================
st.set_page_config(page_title="ETF 籌碼大數據監控面板", layout="wide", initial_sidebar_state="collapsed")


def safe_streamlit_secret(name, default=""):
    """Streamlit Cloud 與 GitHub Actions 都可安全讀取設定。

    GitHub Actions 沒有 .streamlit/secrets.toml，讀取 st.secrets
    會直接拋出 StreamlitSecretNotFoundError，因此必須統一包住例外。
    """
    try:
        value = st.secrets.get(name, default)
        return str(value).strip() if value is not None else default
    except Exception:
        return default

st.markdown("""
    <style>
        #MainMenu {visibility: hidden;}
        header {visibility: hidden;}
        footer {visibility: hidden;}
        .block-container {
            padding-top: 0rem !important;
            padding-bottom: 0rem !important;
            padding-left: 0rem !important;
            padding-right: 0rem !important;
        }
        iframe {
            display: block;
            border: none;
        }
    </style>
""", unsafe_allow_html=True)

SHEET_NAME = "ETF daily"
# 與每日爬蟲使用同一份試算表。優先讀取部署環境設定，方便切換正式表。
SPREADSHEET_ID = (
    os.environ.get("GOOGLE_SPREADSHEET_ID", "").strip()
    or safe_streamlit_secret("GOOGLE_SPREADSHEET_ID")
    or "1Ue-BDdPXwXewkNWe08mf0HlN2yzF9kF2mpNvOSCgvb8"
)
APP_REFRESH_MODE = os.environ.get("APP_REFRESH_MODE", "").strip() == "1"
SNAPSHOT_FILE = Path(__file__).resolve().with_name("app_snapshot.json")
SNAPSHOT_GZIP_FILE = Path(__file__).resolve().with_name("app_snapshot.json.gz")
WORKSHEET_HISTORY = "ETF History"
WORKSHEET_TICKER = "代號"      # 個股代號對照工作表
WORKSHEET_ETF_NAME = "名稱"    # ETF名稱對照工作表

# ETF 分類主設定：首頁、籌碼分布、ETF 交叉比較共用；
# 全市場異動與市場熱度排行只取主動型。
ETF_CATEGORY_CODES = {
    "主動型": "00400A,00401A,00402A,00403A,00404A,00405A,00406A,00407A,00408A,00409A,00410A,00411A,00412A,00413A,00415A,00416A,00418A,00419A,00420A,00421A,00422A,00423A,00425A,00980A,00981A,00982A,00983A,00984A,00985A,00986A,00987A,00988A,00989A,00990A,00991A,00992A,00993A,00994A,00995A,00996A,00997A,00998A,00999A",
    "高息型": "0056,00701,00702,00713,00730,00731,00771,00878,00882,00900,00907,00915,00918,00919,00929,00930,00932,00934,00936,00939,00940,00943,00944,00946,00956,00961,00962,00963,00964,00972",
    "主題型": "0052,0053,0055,00678,00712,00714,00728,00735,00737,00757,00762,00770,00830,00851,00861,00875,00876,00877,00881,00886,00887,00891,00892,00893,00895,00896,00897,00898,00899,00901,00902,00903,00904,00908,00909,00910,00911,00913,00916,00917,00920,00923,00927,00935,00941,00947,00951,00952,00954,00955,00960,00965,009801,009805,009807,009809,009815,009817,009818,009819,009821,009822,009824,009825,009827,009828,009830,009831,009832,009834,009835",
    "海外型": "0061,006205,00636,00639,00645,00646,00652,,00657,00660,00661,00662,00668,00700,00703,00709,00717,00736,00739,00752,00783,00858,00885,00924,00926,00949,00971,009800,009806,009810,009811,009812,009813,009814,009820,009823,009826,009829",
    "市值型": "0050,0051,0057,006201,006203,006204,006206,006207,006208,00690,00692,00733,00850,00888,00894,00905,00912,00921,00922,00928,00938,009802,009803,009804,009808,009816",
    "債券型": "00679B,00687B,00694B,00695B,00696B,00697B,00710B,00711B,00718B,00719B,00720B,00721B,00722B,00723B,00724B,00725B,00740B,00741B,00746B,00751B,00754B,00756B,00758B,00759B,00760B,00761B,00764B,00768B,00772B,00773B,00775B,00777B,00778B,00779B,00780B,00781B,00782B,00784B,00785B,00786B,00787B,00788B,00789B,00790B,00791B,00792B,00793B,00794B,00795B,00799B,00831B,00834B,00836B,00840B,00841B,00842B,00844B,00845B,00846B,00847B,00848B,00849B,00853B,00856B,00857B,00859B,00860B,00862B,00863B,00864B,00865B,00867B,00870B,00889B,00890B,00931B,00933B,00937B,00942B,00945B,00948B,00950B,00953B,00957B,00958B,00959B,00966B,00967B,00968B,00969B,00970B,00981B,00990B",
    "槓桿反向": "00631L,00632R,00633L,00634R,00637L,00638R,00640L,00641R,00647L,00648R,00650L,00651R,00653L,00654R,00655L,00656R,00663L,00664R,00665L,00666R,00669R,00670L,00671R,00673R,00674R,00675L,00676R,00683L,00684R,00685L,00686R,00706L,00707R,00708L,00715L,00852L",
    "期貨型": "00635U,00642U,00643U,00677U",
}
ETF_CATEGORY_ORDER = ["主動型", "高息型", "主題型", "海外型", "市值型", "債券型", "槓桿反向", "期貨型"]
ETF_CATEGORY_MAP = {
    code.strip(): category
    for category, codes in ETF_CATEGORY_CODES.items()
    for code in codes.split(",")
    if code.strip()
}

# FinMind API 金鑰
FINMIND_TOKEN = (
    os.environ.get("FINMIND_TOKEN", "").strip()
    or safe_streamlit_secret("FINMIND_TOKEN")
)
# 請在 Streamlit Secrets 設定 GEMINI_API_KEY，不要把金鑰直接提交到 GitHub。
def get_gemini_api_key():
    try:
        if "GEMINI_API_KEY" in st.secrets:
            value = st.secrets["GEMINI_API_KEY"]
            if value:
                return str(value).strip()
    except Exception as e:
        st.error(f"讀取 Streamlit Secrets 失敗：{e}")

    value = os.environ.get("GEMINI_API_KEY", "")
    return str(value).strip() if value else ""

GEMINI_API_KEY = get_gemini_api_key()
#st.write("GEMINI_API_KEY 已讀取：", bool(GEMINI_API_KEY))

try:
    GEMINI_MODEL = st.secrets.get("GEMINI_MODEL", "gemini-3.8-flash")
except Exception:
    GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")

def clean_company_name(value):
    """清洗台股、美股及全球代號來源中的公司名稱，避免空白或特殊字元造成顯示異常。"""
    text = str(value or "").strip()
    text = re.sub(r"^[\"'’＇]+", "", text)
    text = re.sub(r"\s+", " ", text)
    if text.lower() in {"nan", "none", "null", "undefined", "n/a", "na", "-"}:
        return ""
    return text


def safe_yield_value(value):
    try:
        return float(
            str(value or "")
            .replace("%", "")
            .replace(",", "")
            .strip()
            or 0
        )
    except (TypeError, ValueError):
        return 0.0


def normalise_security_code(value):
    """統一台股、美股與海外市場代號的空白、分隔符及交易所後綴。"""
    text = clean_company_name(value).replace("．", ".")
    text = re.sub(r"\s+", " ", text).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    if text.isdigit() and len(text) < 4:
        text = text.zfill(4)
    if text.isalpha():
        text = f"{text} US"
    return text


def canonical_security_key(value):
    """把同一家公司不同交易所後綴歸到同一個搜尋識別鍵。"""
    text = normalise_security_code(value).upper()
    text = re.sub(r"[._-]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    # 例如 AMZN US、AMZN UQ、AMZN.US、AMZN UW、AMZNUS US 都歸為 AMZN。
    text = re.sub(r"\s+(?:US|U[QW]|UN|UP|UD|UR|UF)$", "", text)
    text = re.sub(r"(?:US)$", "", text) if re.search(r"[A-Z]{2,}US$", text) else text
    return text.strip() or normalise_security_code(value).upper()

# ==========================================
# 2. 獨立安全的連線與資料載入核心
# ==========================================
def get_sheets_client():
    errors = []

    def build_client(credentials):
        """建立 gspread client，並相容 TOML 中以 \\n 保存的私鑰。"""
        data = dict(credentials)
        if data.get("private_key"):
            data["private_key"] = str(data["private_key"]).replace("\\n", "\n")
        return gspread.service_account_from_dict(data)

    # 支援環境變數中的完整 service-account JSON。
    creds_json = os.environ.get("GOOGLE_CREDENTIALS", "")
    if not creds_json:
        try:
            creds_json = st.secrets.get("GOOGLE_CREDENTIALS", "")
        except Exception as exc:
            errors.append(f"讀取 GOOGLE_CREDENTIALS Secret 失敗：{exc}")

    if creds_json:
        try:
            if isinstance(creds_json, dict):
                return build_client(creds_json)
            clean_json = str(creds_json).strip().strip("'").strip('"')
            return build_client(json.loads(clean_json))
        except Exception as exc:
            errors.append(f"GOOGLE_CREDENTIALS JSON 無法解析：{exc}")

    # Streamlit Cloud 常用的 Secrets 寫法：
    # [gcp_service_account]
    # type = "service_account"
    try:
        gcp_secret = st.secrets.get("gcp_service_account")
        if gcp_secret:
            return build_client(gcp_secret)
    except Exception as exc:
        errors.append(f"gcp_service_account Secret 無法使用：{exc}")

    # 也支援直接貼在 Secrets 最上層的 TOML，不要求 [gcp_service_account] 區塊。
    try:
        top_level_secret = dict(st.secrets)
        required_keys = {"type", "project_id", "private_key", "client_email"}
        if required_keys.issubset(top_level_secret):
            return build_client(top_level_secret)
    except Exception as exc:
        errors.append(f"頂層 Secrets 無法使用：{exc}")

    # 本機執行時，從程式所在目錄或目前工作目錄尋找 credentials.json。
    candidate_paths = [
        Path(__file__).resolve().parent / "credentials.json",
        Path(__file__).resolve().parent / "1016" / "credentials.json",
        Path.cwd() / "credentials.json",
    ]
    for json_path in dict.fromkeys(candidate_paths):
        if json_path.exists():
            try:
                with json_path.open("r", encoding="utf-8") as file:
                    return gspread.service_account_from_dict(json.load(file))
            except Exception as exc:
                errors.append(f"{json_path} 無法使用：{exc}")

    detail = " | ".join(errors) if errors else (
        "找不到 GOOGLE_CREDENTIALS、gcp_service_account 或頂層 service account Secrets。"
        "若部署於 Streamlit Cloud，請在 App 設定的 Secrets 加入 [gcp_service_account] 區塊，"
        "填入 service account JSON 欄位，並將該服務帳戶 Email 加入試算表共用名單。"
        "也可使用 GOOGLE_CREDENTIALS Secret 儲存完整 JSON；請勿將憑證提交至 GitHub。"
    )
    print("Google 憑證檢查結果：" + detail)
    st.error(f"Google 憑證載入失敗：{detail}")
    return None

@st.cache_resource
def init_gspread():
    try:
        gc = get_sheets_client()
        if not gc:
            return None
        # 以 ID 開啟可避免同名試算表被讀錯；保留名稱只作為沒有 ID 設定時的相容路徑。
        if SPREADSHEET_ID:
            return gc.open_by_key(SPREADSHEET_ID)
        return gc.open(SHEET_NAME)
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        print(f"Google Sheets 開啟失敗：{detail}")
        st.error(
            "Google 憑證已載入，但無法開啟指定試算表。"
            f"請確認 Spreadsheet ID、共用權限及 Google Sheets API。詳細原因：{detail}"
        )
    return None

# 網頁正常啟動時不連線 Google Sheets；資料由排程產生的快照提供。
# refresh_app_snapshot.py 以 APP_REFRESH_MODE=1 啟動時才會連線更新快照。
sh = init_gspread() if APP_REFRESH_MODE else None


def _normalise_etf_code(value):
    """統一 ETF 代號；例如 Google Sheets 數字 50 還原為 0050。"""
    text = (
        str(value or "")
        .strip()
        .replace("'", "")
        .replace("’", "")
        .replace("＇", "")
    )
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    if text.isdigit():
        # 依分類清單找回被 Google Sheets 去掉的前導零。
        # 例如 639 -> 00639、50 -> 0050，而不是錯誤補成 0639。
        numeric_matches = [
            code for code in ETF_CATEGORY_MAP
            if code.isdigit() and int(code) == int(text)
        ]
        if len(numeric_matches) == 1:
            return numeric_matches[0]
        if len(text) < 4:
            return text.zfill(4)
    return text

@st.cache_data(ttl=300)
def fetch_raw_sheet_data():
    if not sh: 
        return None, "無法連線至 Google 試算表，請檢查憑證設定。"
    try:
        ws = sh.worksheet(WORKSHEET_HISTORY)
        raw_data = ws.get_all_values()
        if not raw_data or len(raw_data) < 2:
            return None, f"工作表「{WORKSHEET_HISTORY}」內沒有足夠的數據列。"
        return raw_data, None
    except Exception as e:
        return None, f"讀取工作表「{WORKSHEET_HISTORY}」失敗: {str(e)}"

@st.cache_data(ttl=300)
def fetch_ticker_mapping():
    if not sh: return {}, "無法連線至 Google 試算表"
    try:
        ws = sh.worksheet(WORKSHEET_TICKER)
        raw_ticker = ws.get_all_values()
        if not raw_ticker or len(raw_ticker) < 1: return {}, None
        
        headers = [str(h).strip() for h in raw_ticker[0]]
        code_idx, name_idx, industry_idx, yield_idx, per_idx, pbr_idx = None, None, None, None, None, None
        
        for idx, h in enumerate(headers):
            if h in ["股票代號", "代號", "成分股代號", "商品代號"]:
                code_idx = idx
            if h in ["公司名稱", "股票名稱", "名稱", "成分股名稱", "商品名稱"]:
                name_idx = idx
            if h in ["產業別", "產業", "行業別", "行業", "Industry"]:
                industry_idx = idx
            if h in ["殖利率", "股利殖利率", "殖利率(%)", "Dividend Yield", "yield"]:
                yield_idx = idx
            if h in ["本益比", "本益比(倍)", "PER", "P/E", "pe"]:
                per_idx = idx
            if h in ["股價淨值比", "股淨比", "PBR", "P/B", "pb"]:
                pbr_idx = idx
                
        if code_idx is None: code_idx = 0
        if name_idx is None: name_idx = 1 if len(headers) > 1 else 0
        
        ticker_map = {}
        for row in raw_ticker[1:]:
            if len(row) > max(code_idx, name_idx):
                code = normalise_security_code(row[code_idx])
                name = clean_company_name(row[name_idx])
                industry = clean_company_name(row[industry_idx]) if (industry_idx is not None and len(row) > industry_idx) else "未分類"
                industry = industry or "未分類"
                dividend_yield = str(row[yield_idx]).strip() if (yield_idx is not None and len(row) > yield_idx) else ""
                pe_value = str(row[per_idx]).strip() if (per_idx is not None and len(row) > per_idx) else ""
                pb_value = str(row[pbr_idx]).strip() if (pbr_idx is not None and len(row) > pbr_idx) else ""
                if code: 
                    ticker_map[code] = {
                        "name": name,
                        "industry": industry,
                        "yield": dividend_yield,
                        "per": pe_value,
                        "pbr": pb_value,
                        "security_key": canonical_security_key(code),
                    }

        # 同一家公司可能同時出現在 US、UQ、UW 或不同分隔格式；
        # 使用最完整名稱作為共同顯示名稱，並把有值的估值欄位補到同公司代號。
        grouped = {}
        for code, item in ticker_map.items():
            key = item.get("security_key") or canonical_security_key(code)
            grouped.setdefault(key, []).append(item)
        for items in grouped.values():
            preferred_name = next(
                (item["name"] for item in sorted(items, key=lambda x: len(x.get("name", "")), reverse=True) if item.get("name")),
                "",
            )
            preferred_industry = next((item.get("industry") for item in items if item.get("industry") not in {"", "未分類"}), "未分類")
            preferred_yield = next((item.get("yield") for item in items if item.get("yield")), "")
            preferred_per = next((item.get("per") for item in items if item.get("per")), "")
            preferred_pbr = next((item.get("pbr") for item in items if item.get("pbr")), "")
            for item in items:
                item["name"] = preferred_name or item.get("name", "")
                item["industry"] = preferred_industry
                item["yield"] = item.get("yield") or preferred_yield
                item["per"] = item.get("per") or preferred_per
                item["pbr"] = item.get("pbr") or preferred_pbr
        return ticker_map, None
    except Exception as e:
        return {}, f"讀取「{WORKSHEET_TICKER}」工作表失敗: {str(e)}"

@st.cache_data(ttl=300)
def fetch_stock_price_history():
    """讀取「代號」工作表 D 欄起的 30 個交易日收盤價。"""
    if not sh:
        return {}, "無法連線至 Google 試算表"
    try:
        raw_ticker = sh.worksheet(WORKSHEET_TICKER).get_all_values()
        if not raw_ticker or len(raw_ticker) < 2:
            return {}, None

        headers = [str(value).strip() for value in raw_ticker[0]]
        code_idx = next((idx for idx, value in enumerate(headers)
                         if value in ["股票代號", "代號", "成分股代號", "商品代號"]), 0)
        date_columns = []
        for idx, header in enumerate(headers):
            if idx < 3:
                continue
            parsed = pd.to_datetime(header, errors="coerce")
            if not pd.isna(parsed):
                date_columns.append((idx, parsed.strftime("%Y-%m-%d")))

        def normalize_stock_code(value):
            return normalise_security_code(value)

        result = {}
        for row in raw_ticker[1:]:
            if len(row) <= code_idx:
                continue
            code = normalize_stock_code(row[code_idx])
            if not code:
                continue
            prices = {}
            for col_idx, date_key in date_columns:
                if col_idx >= len(row):
                    continue
                value = str(row[col_idx]).strip().replace(",", "")
                if not value or value in {"-", "--", "N/A"}:
                    continue
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                if np.isfinite(number):
                    prices[date_key] = number
            result[code] = prices
        return result, None
    except Exception as e:
        return {}, f"讀取「{WORKSHEET_TICKER}」收盤價失敗: {str(e)}"


@st.cache_data(ttl=28800)
def fetch_etf_price_history_cached(etf_codes):
    """補足 ETF 5/20/60/240 日含息報酬所需的還原收盤價 (adjclose)、最近成交量與近一年除息統計。"""
    codes = list(dict.fromkeys(str(code).strip() for code in (etf_codes or []) if str(code).strip()))
    cutoff_ts = (datetime.now() - timedelta(days=365)).timestamp()

    def fetch_one(code):
        for suffix in (".TW", ".TWO"):
            try:
                url = f"https://query1.finance.yahoo.com/v8/finance/chart/{code}{suffix}"
                response = requests.get(
                    url,
                    params={"range": "2y", "interval": "1d", "events": "div,splits"},
                    headers={"User-Agent": "Mozilla/5.0"},
                    timeout=12,
                )
                response.raise_for_status()
                result = response.json().get("chart", {}).get("result") or []
                if not result:
                    continue
                item = result[0]
                timestamps = item.get("timestamp") or []
                indicators = item.get("indicators") or {}
                quote_block = (indicators.get("quote") or [{}])[0]
                closes = quote_block.get("close") or []
                volumes = quote_block.get("volume") or []
                # 優先使用還原權息收盤價 adjclose 以反映含息總報酬。
                adjcloses = (indicators.get("adjclose") or [{}])[0].get("adjclose") or []
                prices = {}
                latest_vol_lots = 0
                for idx, timestamp in enumerate(timestamps):
                    adj_val = adjcloses[idx] if idx < len(adjcloses) else None
                    raw_val = closes[idx] if idx < len(closes) else None
                    close = adj_val if adj_val is not None else raw_val
                    if close is None:
                        continue
                    try:
                        date_key = datetime.fromtimestamp(float(timestamp)).strftime("%Y-%m-%d")
                        value = float(close)
                    except (TypeError, ValueError, OSError):
                        continue
                    if np.isfinite(value) and value > 0:
                        prices[date_key] = value
                        if idx < len(volumes) and volumes[idx] is not None:
                            try:
                                v_shares = float(volumes[idx])
                                if np.isfinite(v_shares) and v_shares > 0:
                                    latest_vol_lots = int(round(v_shares / 1000.0))
                            except (TypeError, ValueError):
                                pass

                # 由 Yahoo Finance events.dividends 計算近 365 日實際現金股利總和
                div_events = (item.get("events") or {}).get("dividends") or {}
                ttm_cash = 0.0
                div_count = 0
                for div_item in div_events.values():
                    try:
                        div_ts = float(div_item.get("date", 0) or 0)
                        amt = float(div_item.get("amount", 0) or 0)
                    except (TypeError, ValueError):
                        continue
                    if div_ts >= cutoff_ts and amt > 0:
                        ttm_cash += amt
                        div_count += 1

                if prices:
                    return code, prices, latest_vol_lots, {"ttm_cash_dividend": round(ttm_cash, 6), "dividend_count": div_count}
            except Exception:
                continue
        return code, {}, 0, None

    price_result = {}
    volume_result = {}
    ttm_div_result = {}
    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(fetch_one, code) for code in codes]
        for future in as_completed(futures):
            code, prices, latest_vol_lots, div_info = future.result()
            if prices:
                price_result[code] = prices
            if latest_vol_lots > 0:
                volume_result[code] = latest_vol_lots
            if div_info and div_info.get("ttm_cash_dividend", 0) > 0:
                ttm_div_result[code] = div_info
    return {"prices": price_result, "volumes": volume_result, "dividends": ttm_div_result}

@st.cache_data(ttl=300)
def fetch_etf_name_mapping():
    if not sh: return {}, "無法連線至 Google 試算表"
    try:
        ws = sh.worksheet(WORKSHEET_ETF_NAME)
        raw_etf = ws.get_all_values()
        if not raw_etf or len(raw_etf) < 1: return {}, None
        
        headers = [str(value).strip() for value in raw_etf[0]]
        code_idx = next((idx for idx, value in enumerate(headers)
                         if value in ["ETF代號", "代號", "商品代號", "股票代號"]), None)
        name_idx = next((idx for idx, value in enumerate(headers)
                         if value in ["ETF名稱", "名稱", "商品名稱", "基金名稱"]), None)

        # 相容原本「序號／代號／名稱」格式，也相容「代號／名稱」格式。
        if code_idx is None:
            code_idx = 1 if len(headers) >= 3 else 0
        if name_idx is None:
            name_idx = 2 if len(headers) >= 3 else 1

        etf_name_map = {}
        for row in raw_etf[1:]:
            if len(row) > max(code_idx, name_idx):
                code = _normalise_etf_code(row[code_idx])
                name = clean_company_name(row[name_idx])
                if code and name and name != "未知名稱":
                    etf_name_map[code] = name
        return etf_name_map, None
    except Exception as e:
        return {}, f"讀取「{WORKSHEET_ETF_NAME}」工作表失敗: {str(e)}"

# ==========================================
# 3. FinMind PBR/PER 快取與查詢
# ==========================================
@st.cache_data(ttl=28800)
def fetch_valuation_weights_cached(stock_codes, date_str):
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        start_dt = dt - timedelta(days=7)
        start_date_str = start_dt.strftime("%Y-%m-%d")
    except Exception:
        start_date_str = date_str

    valid_stocks = sorted({str(code).strip() for code in stock_codes if re.match(r"^\d{4,6}$", str(code).strip())})
    if not valid_stocks:
        return {}

    # 先嘗試一次批次查詢；部分 FinMind 版本不接受沒有 data_id 的請求，
    # 因此若回傳空資料，再以有限併發補查，兼顧速度與結果完整性。
    url = "https://api.finmindtrade.com/api/v4/data"
    params = {"dataset": "TaiwanStockPER", "start_date": start_date_str, "end_date": date_str}
    if FINMIND_TOKEN:
        params["token"] = FINMIND_TOKEN
    result = {}
    try:
        response = requests.get(url, params=params, timeout=20)
        response.raise_for_status()
        records = response.json().get("data", [])
        requested = {str(code).strip() for code in stock_codes}
        for record in records:
            code = str(record.get("stock_id", record.get("data_id", ""))).strip()
            if code not in requested:
                continue
            result[code] = {
                "pbr": float(record.get("PBR", record.get("pbr", 0.0)) or 0.0),
                "per": float(record.get("PER", record.get("per", 0.0)) or 0.0),
            }
    except Exception as exc:
        print(f"FinMind 批次估值無結果，改用個股補查：{exc}")

    def fetch_one(code):
        one_params = {
            "dataset": "TaiwanStockPER",
            "data_id": code,
            "start_date": start_date_str,
            "end_date": date_str,
        }
        if FINMIND_TOKEN:
            one_params["token"] = FINMIND_TOKEN
        try:
            one_response = requests.get(url, params=one_params, timeout=8)
            one_response.raise_for_status()
            rows = one_response.json().get("data", [])
            if not rows:
                return code, None
            row = rows[-1]
            return code, {
                "pbr": float(row.get("PBR", row.get("pbr", 0.0)) or 0.0),
                "per": float(row.get("PER", row.get("per", 0.0)) or 0.0),
            }
        except Exception:
            return code, None

    results = dict(result)
    missing_codes = [code for code in valid_stocks if code not in results]
    with ThreadPoolExecutor(max_workers=12) as executor:
        futures = [executor.submit(fetch_one, code) for code in missing_codes]
        for future in as_completed(futures):
            code, value = future.result()
            if value:
                results[code] = value
    return results


@st.cache_data(ttl=28800)
def fetch_us_valuation_cached(stock_codes):
    """以 Yahoo Finance 補抓美股現價、PE 與 PB；無資料時保留 0。"""
    symbols = sorted({
        str(code).strip().split()[0]
        for code in stock_codes
        if re.match(r"^[A-Za-z][A-Za-z0-9.\-]*\s+US$", str(code).strip(), re.I)
    })
    if not symbols:
        return {}
    result = {}
    for symbol in symbols:
        try:
            response = requests.get(
                "https://query1.finance.yahoo.com/v7/finance/quote",
                params={"symbols": symbol},
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=12,
            )
            response.raise_for_status()
            rows = response.json().get("quoteResponse", {}).get("result", [])
            if not rows:
                continue
            row = rows[0]
            result[f"{symbol} US"] = {
                "price": float(row.get("regularMarketPrice", 0) or 0),
                "per": float(row.get("trailingPE", row.get("forwardPE", 0)) or 0),
                "pbr": float(row.get("priceToBook", 0) or 0),
            }
        except Exception as exc:
            print(f"Yahoo 美股估值讀取失敗 {symbol}: {exc}")
    return result


@st.cache_data(ttl=28800)
def fetch_dividend_policy_cached(stock_codes, price_map, end_date):
    """批次讀取 FinMind TaiwanStockDividend，計算近五年平均現金殖利率。

    殖利率公式：每一年度現金股利 ÷ 目前可用股價 × 100%，再對最近五個股利年度取平均。
    若來源沒有當年度股利或股價，該年度不納入平均，避免把缺值當成 0%。
    """
    valid_stocks = sorted({
        str(code).strip()
        for code in stock_codes
        if re.match(r"^\d{4,6}$", str(code).strip())
    })
    if not valid_stocks:
        return {}

    try:
        end_dt = datetime.strptime(str(end_date), "%Y-%m-%d")
    except (TypeError, ValueError):
        end_dt = datetime.now()
    start_date = (end_dt - timedelta(days=365 * 6)).strftime("%Y-%m-%d")
    url = "https://api.finmindtrade.com/api/v4/data"
    params = {
        "dataset": "TaiwanStockDividend",
        "start_date": start_date,
        "end_date": end_dt.strftime("%Y-%m-%d"),
    }
    if FINMIND_TOKEN:
        params["token"] = FINMIND_TOKEN

    try:
        response = requests.get(url, params=params, timeout=30)
        response.raise_for_status()
        records = response.json().get("data", [])
    except Exception as exc:
        print(f"FinMind 股利政策批次讀取失敗：{exc}")
        return {}

    requested = set(valid_stocks)
    by_stock_year = {}
    for record in records:
        code = str(record.get("stock_id", record.get("data_id", ""))).strip()
        if code not in requested:
            continue
        year = str(record.get("year", record.get("dividend_year", ""))).strip()
        if not year:
            continue
        cash_value = record.get("cash_dividend", record.get("cash_dividend_per_share", record.get("cash_dividend_earnings", 0)))
        cash_dividend = safe_yield_value(cash_value)
        if cash_dividend <= 0:
            continue
        by_stock_year.setdefault(code, {})[year] = cash_dividend

    result = {}
    for code, year_values in by_stock_year.items():
        price = safe_yield_value((price_map or {}).get(code, 0))
        if price <= 0:
            continue
        recent_years = sorted(year_values, reverse=True)[:5]
        annual_yields = [year_values[year] / price * 100 for year in recent_years]
        if not annual_yields:
            continue
        result[code] = {
            "avg_yield_5y": sum(annual_yields) / len(annual_yields),
            "years": len(annual_yields),
            "total_cash_dividend": sum(year_values[year] for year in recent_years),
            "latest_cash_dividend": year_values[recent_years[0]],
        }
    return result

# ==========================================
# 4. 外部即時行情 API 整合
# ==========================================
TWSE_QUOTE_BATCH_SIZE = 25


def _quote_number(value):
    """將證交所的數字欄位安全轉成 float；'-'、空值與逗號都可處理。"""
    if value is None:
        return None
    text = str(value).strip().replace(",", "").replace("%", "")
    if text in {"", "-", "--", "N/A", "null", "None"}:
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _normalise_code(value):
    return (
        str(value or "")
        .strip()
        .replace("'", "")
        .replace("’", "")
        .replace("＇", "")
    )


def fetch_twse_live_data(etf_list):
    """分批讀取證交所行情，避免 179 檔 ETF 造成 URL 過長或請求被拒絕。"""
    valid_etfs = list(dict.fromkeys(
        code for code in (_normalise_etf_code(item) for item in (etf_list or []))
        if code and len(code) >= 4
    ))
    if not valid_etfs:
        return {}

    api_url = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
        "Referer": "https://mis.twse.com.tw/",
        "Accept": "application/json, text/plain, */*",
    }
    twse_market_data = {}

    for start in range(0, len(valid_etfs), TWSE_QUOTE_BATCH_SIZE):
        batch = valid_etfs[start:start + TWSE_QUOTE_BATCH_SIZE]
        channels = [
            channel
            for code in batch
            for channel in (f"tse_{code}.tw", f"otc_{code}.tw")
        ]
        try:
            res = requests.get(
                api_url,
                params={"ex_ch": "|".join(channels), "json": 1, "delay": 0},
                headers=headers,
                timeout=15,
            )
            res.raise_for_status()
            msg_array = res.json().get("msgArray", [])
            for msg in msg_array:
                code = _normalise_etf_code(msg.get("c", ""))
                if not code:
                    continue

                last_price = _quote_number(msg.get("z"))
                yesterday = _quote_number(msg.get("y"))
                vol_val = _quote_number(msg.get("v"))
                # 同時送 tse_ 與 otc_ 時，略過無效空通道，避免覆蓋有效行情或成交量。
                if last_price is None and yesterday is None and not str(msg.get("n", "")).strip():
                    continue
                existing = twse_market_data.get(code)
                if existing and _quote_number(existing.get("price")) is not None and last_price is None and yesterday is None:
                    continue
                if existing and (_quote_number(existing.get("v")) or 0) > (vol_val or 0) and last_price is None:
                    continue
                # 無成交時 z 常是 '-'，畫面仍顯示昨收，漲跌則視為 0。
                display_price = last_price if last_price is not None else yesterday
                change = None
                change_pct = None
                if last_price is not None and yesterday not in (None, 0):
                    change = last_price - yesterday
                    change_pct = change / yesterday * 100

                twse_market_data[code] = {
                    "d": msg.get("d", ""),
                    "name": str(msg.get("n", "")).strip(),
                    "z": msg.get("z", "-"),
                    "y": msg.get("y", "-"),
                    "v": msg.get("v", "0"),
                    "price": display_price,
                    "change": change,
                    "change_pct": change_pct,
                    # 證交所不同市場/時段可能用不同欄位提供估計淨值；沒有時由前端以持股資料估算。
                    "nav": _quote_number(
                        msg.get("i") or msg.get("it") or msg.get("ip")
                        or msg.get("nav") or msg.get("est_nav")
                    ),
                }
        except Exception as exc:
            print(f"證交所行情批次 {start + 1}-{start + len(batch)} 讀取失敗：{exc}")

    return twse_market_data

def process_and_standardize(raw_data, ticker_map=None):
    df = pd.DataFrame(raw_data[1:], columns=raw_data[0])
    df.columns = [str(c).strip() for c in df.columns]
    
    alias_map = {
        "etf": ["ETF代號", "ETF", "ETF碼"],
        # 爬蟲 HISTORY_HEADER 使用「資料日期」，舊資料也可能使用「日期」。
        "date": ["資料日期", "日期", "時間", "Date"],
        "stock": ["成分股代號", "股票代號", "代號", "商品代號"],
        "name": ["成分股名稱", "股票名稱", "公司名稱", "名稱", "商品名稱"], 
        "weight": ["持股權重", "權重", "權重(%)", "持股比例"],
        "volume": ["持有數量", "持有數", "股數", "持有股數", "股數", "持有股數"],
        "price": ["平均成交價格", "成交價格", "平均價格", "單價", "均價", "價格", "Price"],
        "yield": ["殖利率", "股利殖利率", "殖利率(%)", "Dividend Yield", "yield"],
        "per": ["本益比", "本益比(倍)", "PER", "P/E", "pe"],
        "pbr": ["股價淨值比", "股淨比", "PBR", "P/B", "pb"]
    }
    
    rename_dict = {}
    for standard, aliases in alias_map.items():
        for alias in aliases:
            if alias in df.columns:
                rename_dict[alias] = standard
                break
                
    df = df.rename(columns=rename_dict)
    
    missing = [k for k in ["etf", "date", "stock", "weight", "volume"] if k not in df.columns]
    if missing:
        return pd.DataFrame(), f"主要欄位對照失敗。缺少對應: {missing}"

    df['date'] = pd.to_datetime(df['date'], errors='coerce').dt.strftime('%Y-%m-%d')
    df = df.dropna(subset=['date'])
    
    raw_weight = df['weight'].astype(str).str.strip()
    has_explicit_percent = raw_weight.str.contains('%', regex=False).any()
    df['weight'] = pd.to_numeric(
        raw_weight.str.replace('%', '', regex=False)
        .str.replace(',', '', regex=False),
        errors='coerce',
    ).fillna(0.0)
    # 只有來源沒有 '%' 且整欄是小數比例時才轉成百分點。
    # 例如來源為 0.98% 必須保留為 0.98，而不是被放大成 98。
    if not has_explicit_percent and df['weight'].max() <= 1.0:
        df['weight'] = df['weight'] * 100

    df['volume'] = pd.to_numeric(
        df['volume'].astype(str)
        .str.replace(',', '', regex=False)
        .str.replace("'", '', regex=False)
        .str.strip(),
        errors='coerce',
    ).fillna(0.0)

    if 'yield' in df.columns:
        df['yield'] = pd.to_numeric(df['yield'].astype(str).str.replace('%', '', regex=False).str.replace(',', '', regex=False), errors='coerce').fillna(0.0)
    else:
        df['yield'] = 0.0

    for valuation_column in ('per', 'pbr'):
        if valuation_column in df.columns:
            df[valuation_column] = pd.to_numeric(
                df[valuation_column].astype(str).str.replace(',', '', regex=False).str.strip(),
                errors='coerce',
            ).fillna(0.0)
        else:
            df[valuation_column] = 0.0

    if 'price' in df.columns:
        df['price'] = pd.to_numeric(df['price'].astype(str).str.replace(',','', regex=False).str.strip(), errors='coerce').fillna(0.0)
    elif len(raw_data[0]) >= 9:
        col_i = str(raw_data[0][8]).strip()
        if col_i in df.columns:
            df['price'] = pd.to_numeric(df[col_i].astype(str).str.replace(',','', regex=False).str.strip(), errors='coerce').fillna(0.0)
        else:
            df['price'] = 0.0
    else:
        df['price'] = 0.0

    df['stock'] = df['stock'].map(normalise_security_code)
    df['etf'] = df['etf'].map(_normalise_etf_code)
    
    is_pure_english = df['stock'].str.match(r'^[A-Za-z]+$')
    df.loc[is_pure_english, 'stock'] = df.loc[is_pure_english, 'stock'] + ' US'
    
    if 'name' not in df.columns:
        df['name'] = ""
    
    if ticker_map:
        canonical_ticker_map = {}
        for ticker_code, ticker_item in ticker_map.items():
            canonical_ticker_map.setdefault(
                ticker_item.get("security_key") or canonical_security_key(ticker_code),
                ticker_item,
            )

        def ticker_item_for(code):
            return ticker_map.get(code) or canonical_ticker_map.get(canonical_security_key(code), {})

        source_names = df['name'].map(clean_company_name)
        mapped_names = df['stock'].apply(
            lambda x: clean_company_name(ticker_item_for(x).get('name', ''))
        )
        # 對照表沒有名稱時保留 ETF History 原始名稱，避免整批顯示「未知名稱」。
        df['name'] = mapped_names.where(mapped_names.ne(''), source_names)
        df['industry'] = df['stock'].apply(lambda x: ticker_item_for(x).get('industry', '未分類') or '未分類')
        df['yield'] = df.apply(
            lambda row: row['yield'] if row['yield'] else safe_yield_value(ticker_item_for(row['stock']).get('yield', 0)),
            axis=1,
        )
        for valuation_column in ('per', 'pbr'):
            df[valuation_column] = df.apply(
                lambda row: row[valuation_column] if row[valuation_column] else safe_yield_value(ticker_item_for(row['stock']).get(valuation_column, 0)),
                axis=1,
            )
    else:
        df['name'] = df['name'].map(clean_company_name)
        df['industry'] = '未分類'

    df['security_key'] = df['stock'].map(canonical_security_key)
        
    return df, None

# ==========================================
# 5. 主核心資料結構轉換
# ==========================================
def fetch_backend_data_to_json():
    raw_data, err_msg = fetch_raw_sheet_data()
    if err_msg:
        st.error(f"歷史資料讀取失敗：{err_msg}")
        return "[]", {}, {}, {}, {}, {}
        
    ticker_map, _ = fetch_ticker_mapping()
    etf_name_map, _ = fetch_etf_name_mapping()
    
    df, clean_err = process_and_standardize(raw_data, ticker_map=ticker_map)
    if clean_err:
        st.error(f"歷史資料欄位解析失敗：{clean_err}")
        st.write("ETF History 實際表頭：", raw_data[0] if raw_data else [])
        return "[]", {}, {}, {}, {}, {}
    if df.empty:
        st.error("ETF History 已讀取，但日期解析後沒有可用資料。")
        st.write("ETF History 實際表頭：", raw_data[0] if raw_data else [])
        st.write("ETF History 前三筆資料：", raw_data[1:4] if raw_data else [])
        return "[]", {}, {}, {}, {}, {}

    price_history, price_err = fetch_stock_price_history()
    if price_err:
        print(f"收盤價資料讀取略過：{price_err}")
    
    all_etfs = sorted(list(df['etf'].dropna().unique()))
    # 「代號」工作表若只有近 30 日，補用 ETF 市場歷史價格，讓 60/240 日含息報酬仍有資料來源。
    external_etf_bundle = fetch_etf_price_history_cached(tuple(all_etfs))
    external_etf_history = external_etf_bundle.get("prices", {}) if isinstance(external_etf_bundle, dict) else {}
    external_etf_volumes = external_etf_bundle.get("volumes", {}) if isinstance(external_etf_bundle, dict) else {}
    for code, prices in external_etf_history.items():
        if len(prices) > len(price_history.get(code, {})):
            price_history[code] = prices
    twse_live_market = fetch_twse_live_data(all_etfs)
    # 補齊單檔成交量：若 MIS 成交量為 0 或缺失，改用 Yahoo 最新交易日成交張數補齊。
    for code in all_etfs:
        quote = twse_live_market.get(code)
        ext_vol = external_etf_volumes.get(code, 0)
        if ext_vol > 0:
            if not quote:
                twse_live_market[code] = {"v": str(ext_vol)}
            elif (_quote_number(quote.get("v")) or 0) <= 0:
                quote["v"] = str(ext_vol)
    # 名稱工作表缺漏時，使用證交所行情回傳的 n 欄補齊 ETF 名稱。
    for code, quote in twse_live_market.items():
        quote_name = str(quote.get("name", "")).strip()
        if quote_name and (not etf_name_map.get(code) or etf_name_map[code] == "未知名稱"):
            etf_name_map[code] = quote_name
    
    latest_date = df['date'].max()
    unique_stocks = df['stock'].dropna().unique().tolist()

    # 估值與殖利率分開處理；其中一個 API 失敗時，不得清空另一個已取得的結果。
    try:
        val_map = fetch_valuation_weights_cached(unique_stocks, latest_date)
        val_map.update(fetch_us_valuation_cached(unique_stocks))
        df['pbr'] = df.apply(
            lambda row: row['pbr'] or val_map.get(row['stock'], {}).get("pbr", 0.0),
            axis=1,
        )
        df['per'] = df.apply(
            lambda row: row['per'] or val_map.get(row['stock'], {}).get("per", 0.0),
            axis=1,
        )
        df['price'] = df.apply(
            lambda row: row['price'] or val_map.get(row['stock'], {}).get("price", 0.0),
            axis=1,
        )
    except Exception as exc:
        print(f"估值資料讀取失敗，保留既有欄位：{exc}")

    try:
        latest_price_map = (
            df[df['date'] == latest_date]
            .groupby('stock')['price']
            .last()
            .to_dict()
        )
        for code in unique_stocks:
            if safe_yield_value(latest_price_map.get(code, 0)) > 0:
                continue
            history = price_history.get(code, {})
            if history:
                latest_price_map[code] = history[sorted(history)[-1]]

        dividend_map = fetch_dividend_policy_cached(
            unique_stocks,
            latest_price_map,
            latest_date,
        )
        df['dividend_yield_5y'] = df['stock'].map(
            lambda code: dividend_map.get(code, {}).get('avg_yield_5y', 0.0)
        ).fillna(0.0)
        df['yield'] = df.apply(
            lambda row: row['yield'] if row['yield'] > 0 else row['dividend_yield_5y'],
            axis=1,
        )
    except Exception as exc:
        print(f"殖利率資料讀取失敗，保留既有欄位：{exc}")
        if 'dividend_yield_5y' not in df.columns:
            df['dividend_yield_5y'] = 0.0
    
    records = df.to_dict(orient="records")
    return json.dumps(records, ensure_ascii=False), {}, twse_live_market, ticker_map, etf_name_map, price_history


@st.cache_data(ttl=900)
def fetch_gemini_insight(summary_text, api_key):
    """用精簡後的異動摘要請 Gemini 產生可讀的市場分析。"""
    if not api_key:
        return "尚未設定 GEMINI_API_KEY；請在 Streamlit Secrets 加入後重新整理。"
    model = os.environ.get("GEMINI_MODEL", "")
    if not model:
        try:
            model = st.secrets.get("GEMINI_MODEL", "gemini-3.8-flash")
        except Exception:
            model = "gemini-3.8-flash"
    if isinstance(model, dict) or hasattr(model, "get"):
        model = model.get("GEMINI_MODEL", model.get("model", "gemini-3.8-flash"))
    model = str(model).strip().strip('"').strip("'") or "gemini-3.8-flash"
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    prompt = f"""你是 ETF 資料摘要助理。只能根據「資料摘要」中明確出現的代號、名稱、日期、持有股數與異動數字回答。
禁止使用外部新聞、網路知識、基金名稱推測投資策略，也禁止補寫摘要沒有提供的原因。
若資料不足，必須明確寫「資料不足，無法從目前資料判斷」，不可猜測。
請使用繁體中文輸出：
1. 資料涵蓋日期與比較日期
2. 明確列出的主要加碼與減碼標的
3. 若資料中明確有主動型 ETF 共識，僅摘要該共識
4. 資料限制
最後加上「這不是投資建議」。

資料摘要：
{summary_text}"""
    try:
        response = requests.post(
            endpoint,
            params={"key": api_key},
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=25,
        )
        if response.status_code >= 400:
            # 不把包含 API key 的完整 URL 放到頁面上，並給出可操作的診斷訊息。
            detail = response.text[:500].replace("\n", " ")
            return (
                f"Gemini 分析暫時無法取得（HTTP {response.status_code}，模型 {model}）。"
                "請確認 GEMINI_API_KEY 是單一字串、Generative Language API 已啟用，"
                f"以及模型名稱可用。服務回應：{detail}"
            )
        payload = response.json()
        return payload["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception as exc:
        return f"Gemini 分析暫時無法取得（模型 {model}）：{type(exc).__name__}: {exc}"


def build_gemini_summary(df):
    if df.empty:
        return "目前沒有可分析的資料。"
    dates = sorted(df["date"].dropna().unique())
    latest_date = dates[-1]
    previous_date = dates[-2] if len(dates) > 1 else None
    latest = df[df["date"] == latest_date].copy()
    current = latest.groupby(["stock", "name"], dropna=False)["volume"].sum()
    lines = [f"最新日期：{latest_date}", f"資料筆數：{len(latest)}"]
    if previous_date:
        previous = df[df["date"] == previous_date].groupby(["stock", "name"], dropna=False)["volume"].sum()
        diff = current.subtract(previous, fill_value=0).sort_values()
        sell = diff.head(12)
        buy = diff.tail(12).sort_values(ascending=False)
        lines.append(f"比較日期：{previous_date} → {latest_date}")
        lines.append("主要加碼：" + "；".join(f"{idx[0]} {idx[1]} {int(value):,}股" for idx, value in buy.items()))
        lines.append("主要減碼：" + "；".join(f"{idx[0]} {idx[1]} {int(value):,}股" for idx, value in sell.items()))
        latest_etf = latest.groupby("etf")["volume"].sum()
        previous_etf = df[df["date"] == previous_date].groupby("etf")["volume"].sum()
        etf_diff = latest_etf.subtract(previous_etf, fill_value=0).sort_values()
        lines.append("ETF 持有量方向（減碼→加碼）：" + "；".join(f"{code} {int(value):+,}股" for code, value in pd.concat([etf_diff.head(6), etf_diff.tail(6)]).items()))
    etf_weight = latest.groupby("etf")["weight"].sum().sort_values(ascending=False).head(12)
    lines.append("資料中權重最高 ETF：" + "；".join(f"{code} {value:.2f}%" for code, value in etf_weight.items()))
    return "\n".join(lines)


def build_gemini_etf_summary(df, etf_code):
    """只建立單一 ETF 的可追溯摘要，供 Gemini 使用；不混入其他 ETF。"""
    if df.empty or "etf" not in df.columns:
        return f"ETF：{etf_code}\n目前沒有可用資料。"
    one = df[df["etf"].astype(str) == str(etf_code)].copy()
    if one.empty:
        return f"ETF：{etf_code}\n目前沒有可用資料。"
    dates = sorted(one["date"].dropna().unique())
    latest_date = dates[-1]
    latest = one[one["date"] == latest_date]
    lines = [f"ETF：{etf_code}", f"最新日期：{latest_date}", f"最新持股列數：{len(latest)}"]
    top = latest.sort_values("weight", ascending=False).head(10)
    lines.append("最新前十大持股：" + "；".join(
        f"{row.stock} {row.name} 權重 {float(row.weight):.2f}%" for _, row in top.iterrows()
    ))
    if len(dates) > 1:
        previous = one[one["date"] == dates[-2]].groupby("stock")["volume"].sum()
        current = latest.groupby("stock")["volume"].sum()
        diff = current.subtract(previous, fill_value=0).sort_values()
        lines.append(f"比較日期：{dates[-2]} → {latest_date}")
        lines.append("增加持股：" + "；".join(f"{code} {int(value):+,}股" for code, value in diff.tail(10).sort_values(ascending=False).items() if value > 0) or "無")
        lines.append("減少持股：" + "；".join(f"{code} {int(value):+,}股" for code, value in diff.head(10).items() if value < 0) or "無")
    return "\n".join(lines)

# ==========================================
# 6. 主渲染邏輯
# ==========================================

CRAWLER_SHEETS = {
    "discount": ("ETF折溢價", "data"),
    "dividend": ("ETF除權息", "events"),
    "institutional": ("三大法人", "data"),
    "shares_flow": ("ETF資金流向", "data"),
}


@st.cache_data(ttl=300, show_spinner=False)
def fetch_crawler_sheet_payload(worksheet_title, root_key):
    """從 Google Sheets 還原 metadata 與 JSON 明細列。"""
    if not sh:
        return None, "Google Sheets 尚未連線。"
    try:
        values = sh.worksheet(worksheet_title).get_all_values()
        if not values or values[0][:2] != ["record_type", "payload_json"]:
            return None, f"工作表「{worksheet_title}」格式不符。"

        metadata = {}
        records = []
        for row in values[1:]:
            if len(row) < 2 or not row[1].strip():
                continue
            parsed = json.loads(row[1])
            if row[0] == "meta" and isinstance(parsed, dict):
                metadata = parsed
            elif row[0] == "data" and isinstance(parsed, dict):
                records.append(parsed)

        return {**metadata, root_key: records}, None
    except Exception as exc:
        return None, f"讀取工作表「{worksheet_title}」失敗：{exc}"


def load_crawler_data():
    """優先從 Google Sheets 載入爬蟲資料，失敗時使用本機 JSON 備援。"""
    filenames = {
        "discount": "etf_discount_premium.json",
        "dividend": "etf_dividend_calendar.json",
        "institutional": "institutional_investors.json",
        "shares_flow": "etf_shares_flow.json",
    }
    root_keys = {key: config[1] for key, config in CRAWLER_SHEETS.items()}
    app_dir = Path(__file__).resolve().parent if "__file__" in globals() else Path.cwd()
    cwd = Path.cwd()
    base_dirs = list(dict.fromkeys([
        app_dir,
        app_dir / "1016",
        cwd,
        cwd / "1016",
        Path(r"C:\Users\user\Desktop\1016"),
    ]))
    results = {}
    missing = []
    sheet_failures = []
    for key, fname in filenames.items():
        worksheet_title, root_key = CRAWLER_SHEETS[key]
        # 正常網頁啟動只讀取本機快照／JSON，不嘗試連線 Google Sheets。
        data, sheet_error = (None, None)
        if APP_REFRESH_MODE:
            data, sheet_error = fetch_crawler_sheet_payload(worksheet_title, root_key)
        if data is None or not isinstance(data.get(root_keys[key]), list):
            sheet_failures.append(f"{worksheet_title}（{sheet_error or '資料格式不符'}）")
            data = None
        for bdir in base_dirs:
            if data is not None:
                break
            p = bdir / fname
            if p.exists():
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        local_data = json.load(f)
                    if isinstance(local_data, dict) and isinstance(local_data.get(root_keys[key]), list):
                        data = local_data
                    else:
                        print(f"本機 JSON 格式不符，略過：{p}")
                except Exception as exc:
                    print(f"讀取 {p} 失敗: {exc}")
        if data is None:
            missing.append(fname)
        results[key] = data if data is not None else {}
    if missing:
        st.warning(
            f"Google Sheets 與本機備援都沒有可用資料：{', '.join(missing)}。"
            "請確認試算表工作表、Google 憑證，以及 GitHub Actions 的 GOOGLE_CREDENTIALS Secret。"
        )
    elif sheet_failures and APP_REFRESH_MODE:
        st.warning(
            f"部分 Google Sheets 工作表讀取失敗（{'; '.join(sheet_failures)}），目前顯示本機 JSON 備援資料。"
        )
    return (
        results["discount"],
        results["dividend"],
        results["institutional"],
        results["shares_flow"],
    )


def load_dashboard_snapshot():
    """優先讀取壓縮快照；正常網頁啟動不連線 Sheets。"""
    try:
        if SNAPSHOT_GZIP_FILE.exists():
            with gzip.open(SNAPSHOT_GZIP_FILE, "rt", encoding="utf-8") as file:
                snapshot = json.load(file)
        elif SNAPSHOT_FILE.exists():
            with SNAPSHOT_FILE.open("r", encoding="utf-8") as file:
                snapshot = json.load(file)
        else:
            return None, (
                f"找不到 {SNAPSHOT_GZIP_FILE.name} "
                f"或 {SNAPSHOT_FILE.name}"
            )

        required = {"json_data", "ticker_map", "etf_name_map", "price_history", "crawler"}
        missing = required.difference(snapshot)
        if missing:
            return None, f"快照缺少欄位：{', '.join(sorted(missing))}"
        return snapshot, None
    except Exception as exc:
        return None, f"快照讀取失敗：{exc}"

def main():
    snapshot, snapshot_error = load_dashboard_snapshot()
    if snapshot:
        snapshot_updated_at = snapshot.get("updated_at", "")
        json_data = snapshot.get("json_data", "[]")
        ticker_map = snapshot.get("ticker_map", {})
        etf_name_map = snapshot.get("etf_name_map", {})
        price_history = snapshot.get("price_history", {})
        twse_live_market = snapshot.get("twse_live_market", {})
        crawler = snapshot.get("crawler", {})
        discount_data = crawler.get("discount", {})
        dividend_data = crawler.get("dividend", {})
        institutional_data = crawler.get("institutional", {})
        shares_flow_data = crawler.get("shares_flow", {})
        gemini_insight = snapshot.get("gemini_insight", "")
        gemini_by_etf = snapshot.get("gemini_by_etf", {})
        etf_ttm_dividends = snapshot.get("etf_ttm_dividends", {})
        # 若既有快照尚未包含近一年配息或部分成交量，使用快取補齊（8 小時快取）。
        if not etf_ttm_dividends and json_data and json_data != "[]":
            try:
                parsed_rows = json.loads(json_data)
                etf_codes_missing = tuple(sorted({str(r.get("etf", "")).strip() for r in parsed_rows if r.get("etf")}))
                if etf_codes_missing:
                    bundle = fetch_etf_price_history_cached(etf_codes_missing)
                    etf_ttm_dividends = bundle.get("dividends", {})
                    ext_vols = bundle.get("volumes", {})
                    for code, vol_lots in ext_vols.items():
                        if vol_lots > 0:
                            q = twse_live_market.get(code)
                            if not q:
                                twse_live_market[code] = {"v": str(vol_lots)}
                            elif (_quote_number(q.get("v")) or 0) <= 0:
                                q["v"] = str(vol_lots)
            except Exception as exc:
                print(f"補齊配息與成交量快取略過：{exc}")
    else:
        # 沒有快照時仍先顯示介面，不因 Sheets 暫時失敗而卡住。
        snapshot_updated_at = ""
        json_data = "[]"
        ticker_map, etf_name_map, price_history = {}, {}, {}
        twse_live_market = {}
        # 正常網頁啟動不再連線 Google Sheets，也不依賴本機 crawler JSON。
        # 請由 refresh_app_snapshot.py 先產生完整快照。
        discount_data = {}
        dividend_data = {}
        institutional_data = {}
        shares_flow_data = {}
        gemini_insight = "目前沒有可用的資料快照，請先執行 refresh_app_snapshot.py。"
        gemini_by_etf = {}
        etf_ttm_dividends = {}
        print(snapshot_error)
    twse_json = json.dumps(twse_live_market, ensure_ascii=False)
    ticker_json = json.dumps(ticker_map, ensure_ascii=False)
    etf_name_json = json.dumps(etf_name_map, ensure_ascii=False)
    price_history_json = json.dumps(price_history, ensure_ascii=False)
    etf_category_json = json.dumps(ETF_CATEGORY_MAP, ensure_ascii=False)
    discount_json = json.dumps(discount_data, ensure_ascii=False)
    dividend_json = json.dumps(dividend_data, ensure_ascii=False)
    institutional_json = json.dumps(institutional_data, ensure_ascii=False)
    shares_flow_json = json.dumps(shares_flow_data, ensure_ascii=False)
    gemini_insight_json = json.dumps(gemini_insight, ensure_ascii=False)
    gemini_by_etf_json = json.dumps(gemini_by_etf, ensure_ascii=False)
    etf_ttm_div_json = json.dumps(etf_ttm_dividends, ensure_ascii=False)
    snapshot_updated_json = json.dumps(snapshot_updated_at, ensure_ascii=False)

    html_template = """
    <!DOCTYPE html>
    <html lang="zh-Hant">
    <head>
      <meta charset="UTF-8">
      <meta name="viewport" content="width=device-width, initial-scale=1">
      <title>ETF 籌碼大數據監控面板</title>
      <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
      <link href="https://fonts.googleapis.com/css2?family=Noto+Sans+TC:wght@400;500;700&display=swap" rel="stylesheet">
      <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bootstrap-icons@1.10.0/font/bootstrap-icons.css">
      <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
      
      <style>
        body {
          font-family: 'Noto Sans TC', sans-serif;
          background-color: #f4f6f9;
          color: #333;
        }
        .category-badge {
          display: inline-block;
          padding: 2px 8px;
          border-radius: 999px;
          font-size: 0.72rem;
          font-weight: 700;
          white-space: nowrap;
          border: 1px solid transparent;
        }
        .category-active { color: #7c2d12; background: #ffedd5; border-color: #fdba74; }
        .category-dividend { color: #166534; background: #dcfce7; border-color: #86efac; }
        .category-theme { color: #6b21a8; background: #f3e8ff; border-color: #d8b4fe; }
        .category-overseas { color: #1e40af; background: #dbeafe; border-color: #93c5fd; }
        .category-market { color: #155e75; background: #cffafe; border-color: #67e8f9; }
        .category-bond { color: #3730a3; background: #e0e7ff; border-color: #a5b4fc; }
        .category-leveraged { color: #991b1b; background: #fee2e2; border-color: #fca5a5; }
        .category-futures { color: #854d0e; background: #fef9c3; border-color: #fde047; }
        .category-unknown { color: #475569; background: #f1f5f9; border-color: #cbd5e1; }
        .category-filter-label { font-weight: 700; color: #475569; white-space: nowrap; }
        .category-tabs { display: flex; flex-wrap: wrap; gap: 6px; }
        .category-tab {
          border: 1px solid #cbd5e1;
          background: #fff;
          color: #475569;
          border-radius: 999px;
          padding: 6px 14px;
          font-weight: 700;
          cursor: pointer;
        }
        .category-tab:hover, .category-tab.active { color: #fff; border-color: #1e3c72; background: #1e3c72; }
        .category-tab.tab-active.active { background: #c2410c; border-color: #c2410c; }
        .category-tab.tab-dividend.active { background: #15803d; border-color: #15803d; }
        .category-tab.tab-theme.active { background: #7e22ce; border-color: #7e22ce; }
        .category-tab.tab-overseas.active { background: #1d4ed8; border-color: #1d4ed8; }
        .category-tab.tab-market.active { background: #0e7490; border-color: #0e7490; }
        .category-tab.tab-bond.active { background: #3730a3; border-color: #3730a3; }
        .category-tab.tab-leveraged.active { background: #991b1b; border-color: #991b1b; }
        .category-tab.tab-futures.active { background: #854d0e; border-color: #854d0e; }
        .nav-source-badge {
          display: inline-block;
          font-size: 0.68rem;
          padding: 1px 6px;
          border-radius: 4px;
          font-weight: 600;
          vertical-align: middle;
          margin-left: 4px;
        }
        .nav-src-official { background: #dbeafe; color: #1e40af; border: 1px solid #93c5fd; }
        .nav-src-est { background: #fef3c7; color: #92400e; border: 1px solid #fcd34d; }
        .nav-src-proxy { background: #f1f5f9; color: #475569; border: 1px solid #cbd5e1; }
        .nav-group-bar {
          display: flex;
          flex-wrap: nowrap;
          overflow-x: auto;
          -webkit-overflow-scrolling: touch;
          gap: 8px;
          padding-bottom: 6px;
          scrollbar-width: thin;
        }
        .nav-group-btn {
          flex: 0 0 auto;
          white-space: nowrap;
          border: 1px solid #cbd5e1;
          background: #fff;
          color: #334155;
          font-weight: 700;
          font-size: 0.92rem;
          padding: 0.5rem 1rem;
          border-radius: 999px;
          cursor: pointer;
          transition: all 0.15s;
        }
        .nav-group-btn:hover { background: #f1f5f9; border-color: #94a3b8; }
        .nav-group-btn.active {
          background: #1e3c72;
          color: #fff;
          border-color: #1e3c72;
          box-shadow: 0 2px 6px rgba(30,60,114,0.22);
        }
        .navbar {
          background: linear-gradient(135deg, #1e3c72 0%, #2a5298 100%);
          box-shadow: 0 4px 12px rgba(0,0,0,0.1);
        }
        .card {
          border: none;
          border-radius: 12px;
          box-shadow: 0 4px 6px rgba(0,0,0,0.05);
          margin-bottom: 1.5rem;
          background-color: #fff;
        }
        .card-header {
          background-color: #fff;
          border-bottom: 1px solid #edf2f9;
          font-weight: 700;
          font-size: 1.1rem;
          padding: 1rem 1.25rem;
          border-top-left-radius: 12px !important;
          border-top-right-radius: 12px !important;
        }
        .table { margin-bottom: 0; }
        .table th {
          background-color: #f8fafd;
          color: #4a5568;
          font-weight: 600;
        }
        .meta-card {
          background: #ffffff;
          border-left: 4px solid #2a5298;
          padding: 12px;
          border-radius: 8px;
          box-shadow: 0 2px 4px rgba(0,0,0,0.04);
          text-align: center;
        }
        .meta-label {
          font-size: 0.85rem;
          color: #718096;
          margin-bottom: 4px;
        }
        .meta-value {
          font-size: 1.15rem;
          font-weight: 700;
          color: #1a202c;
        }
        .nav-tabs .nav-link {
          border: none;
          color: #4a5568;
          font-weight: 500;
          padding: 0.6rem 1.1rem;
          border-radius: 8px;
          cursor: pointer;
          white-space: nowrap;
        }
        #mainTabs {
          display: flex;
          flex-wrap: nowrap;
          overflow-x: auto;
          -webkit-overflow-scrolling: touch;
          gap: 6px;
          align-items: center;
          padding-bottom: 6px;
          scrollbar-width: thin;
        }
        #mainTabs .nav-item { flex: 0 0 auto; }
        #mainTabs .nav-item.group-hidden { display: none !important; }
        @media (max-width: 1200px) {
          .nav-tabs .nav-link { padding: 0.55rem 0.85rem; font-size: 0.9rem; }
        }
        .nav-tabs .nav-link.active {
          background-color: #e2e8f0;
          color: #1e3c72;
          font-weight: 700;
        }
        .custom-tab-content { display: none; }
        .custom-tab-content.active { display: block; }
        .loading-overlay {
          position: fixed;
          top: 0; left: 0; width: 100%; height: 100%;
          background: rgba(255,255,255,0.75);
          display: flex; justify-content: center; align-items: center;
          z-index: 9999;
        }
        .etf-list-group { max-height: 700px; overflow-y: auto; }
        .etf-item-btn {
          text-align: left;
          border-radius: 8px !important;
          margin-bottom: 4px;
          border: 1px solid #e2e8f0;
          transition: all 0.2s;
        }
        .etf-item-btn:hover { background-color: #f1f5f9; }
        .etf-item-btn.active {
          background-color: #1e3c72 !important;
          border-color: #1e3c72 !important;
          color: #fff !important;
          font-weight: bold;
          box-shadow: inset 4px 0 0 #93c5fd, 0 2px 5px rgba(30,60,114,0.22);
        }
        .etf-item-btn.active .text-muted { color: rgba(255,255,255,0.82) !important; }
        .etf-item-btn:focus-visible, .navbar-tool-btn:focus-visible {
          outline: 3px solid rgba(147,197,253,0.85);
          outline-offset: 2px;
        }
        .navbar-tool-btn {
          border: 1px solid rgba(255,255,255,0.45);
          color: #fff;
          background: rgba(255,255,255,0.12);
          font-size: 0.78rem;
          padding: 0.3rem 0.55rem;
        }
        .navbar-tool-btn:hover, .navbar-tool-btn.active {
          color: #1e3c72;
          background: #fff;
          border-color: #fff;
        }
        .etf-change-chart-wrap { position: relative; height: 360px; }

        /* 異動屬性徽章樣式 (新增/加碼/減持/剔除) */
        .badge-nature-new {
          background: linear-gradient(135deg, #ff8c00, #ff5500);
          color: #ffffff;
          padding: 4px 10px;
          border-radius: 20px;
          font-size: 0.8rem;
          font-weight: 700;
          box-shadow: 0 2px 4px rgba(255,140,0,0.25);
          display: inline-flex;
          align-items: center;
        }
        .badge-nature-up {
          background: linear-gradient(135deg, #ef4444, #dc2626);
          color: #ffffff;
          padding: 4px 10px;
          border-radius: 20px;
          font-size: 0.8rem;
          font-weight: 700;
          box-shadow: 0 2px 4px rgba(239,68,68,0.25);
          display: inline-flex;
          align-items: center;
        }
        .badge-nature-down {
          background: linear-gradient(135deg, #10b981, #059669);
          color: #ffffff;
          padding: 4px 10px;
          border-radius: 20px;
          font-size: 0.8rem;
          font-weight: 700;
          box-shadow: 0 2px 4px rgba(16,185,129,0.25);
          display: inline-flex;
          align-items: center;
        }
        .badge-nature-delete {
          background: linear-gradient(135deg, #475569, #334155);
          color: #ffffff;
          padding: 4px 10px;
          border-radius: 20px;
          font-size: 0.8rem;
          font-weight: 700;
          box-shadow: 0 2px 4px rgba(71,85,105,0.25);
          display: inline-flex;
          align-items: center;
        }

        /* 經理人連續操作動向徽章樣式 */
        .badge-trend-buy {
          background-color: #fef2f2;
          color: #dc2626;
          border: 1px solid #fecaca;
          padding: 5px 12px;
          border-radius: 20px;
          font-weight: 700;
          font-size: 0.85rem;
          display: inline-flex;
          align-items: center;
          box-shadow: 0 1px 2px rgba(220,38,38,0.05);
        }
        .badge-trend-sell {
          background-color: #f0fdf4;
          color: #166534;
          border: 1px solid #bbf7d0;
          padding: 5px 12px;
          border-radius: 20px;
          font-weight: 700;
          font-size: 0.85rem;
          display: inline-flex;
          align-items: center;
          box-shadow: 0 1px 2px rgba(22,101,52,0.05);
        }
        .badge-nature-new-pill {
          background-color: #fff7ed;
          color: #c2410c;
          border: 1px solid #ffedd5;
          padding: 5px 12px;
          border-radius: 20px;
          font-weight: 700;
          font-size: 0.85rem;
          display: inline-flex;
          align-items: center;
        }
        .badge-nature-delete-pill {
          background-color: #f8fafc;
          color: #475569;
          border: 1px solid #e2e8f0;
          padding: 5px 12px;
          border-radius: 20px;
          font-weight: 700;
          font-size: 0.85rem;
          display: inline-flex;
          align-items: center;
        }

        .etf-title-display {
          font-size: 1.5rem;
          font-weight: 700;
          color: #1e3c72;
          margin-bottom: 0.75rem;
          padding-left: 4px;
          display: flex;
          align-items: center;
        }
        .update-date-text { font-size: 0.9rem; font-weight: 400; color: #6c757d; margin-left: 12px; }
        .suggestion-box {
          position: absolute;
          background: white;
          border: 1px solid #ced4da;
          border-top: none;
          z-index: 1000;
          max-height: 200px;
          overflow-y: auto;
          width: 100%;
          border-bottom-left-radius: 8px;
          border-bottom-right-radius: 8px;
          box-shadow: 0 4px 6px rgba(0,0,0,0.1);
        }
        .suggestion-item { padding: 10px 15px; cursor: pointer; }
        .suggestion-item:hover { background-color: #f1f5f9; }
        .selected-stock-tag {
          background-color: #e2e8f0;
          color: #1e3c72;
          padding: 4px 10px;
          border-radius: 20px;
          font-weight: 500;
          font-size: 0.9rem;
          display: inline-flex;
          align-items: center;
          gap: 6px;
        }
        .selected-stock-tag i { cursor: pointer; color: #ef4444; }
        .home-table { width: 100%; table-layout: fixed; border-collapse: collapse; }
        .home-table th, .home-table td {
          vertical-align: middle;
          text-align: center !important;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .home-table th {
          background-color: #fff !important;
          color: #555 !important;
          font-weight: 600;
          border-bottom: 1px solid #dee2e6;
          padding: 10px 6px;
        }
        .home-table td {
          padding: 10px 6px;
          border-bottom: 1px solid #dee2e6;
          background-color: #fff !important;
        }
        .home-table th:nth-child(2), .home-table td:nth-child(2) { text-align: left !important; }
        .home-table th:nth-child(1), .home-table td:nth-child(1) { width: 8%; }
        .home-table th:nth-child(2), .home-table td:nth-child(2) { width: 12%; }
        .home-table th:nth-child(3), .home-table td:nth-child(3) { width: 8%; }
        .home-table th:nth-child(4), .home-table td:nth-child(4) { width: 7.5%; }
        .home-table th:nth-child(5), .home-table td:nth-child(5) { width: 8.5%; }
        .home-table th:nth-child(6), .home-table td:nth-child(6) { width: 12%; }
        .home-table th:nth-child(7), .home-table td:nth-child(7) { width: 8.5%; }
        .home-table th:nth-child(8), .home-table td:nth-child(8) { width: 8%; }
        .home-table th:nth-child(9), .home-table td:nth-child(9) { width: 9.5%; }
        .home-table th:nth-child(10), .home-table td:nth-child(10), .home-table th:nth-child(11), .home-table td:nth-child(11) { width: 9%; }
        @media (max-width: 768px) {
          .container-fluid { padding-left: 8px !important; padding-right: 8px !important; }
          .navbar-brand { font-size: .95rem; }
          .home-table-responsive { overflow: visible !important; }
          .home-table, .home-table tbody, .home-table tr, .home-table td { display: block; width: 100% !important; }
          .home-table thead { display: none; }
          .home-table tr { margin-bottom: 12px; border: 1px solid #dbe3ec; border-radius: 10px; background: #fff; box-shadow: 0 2px 6px rgba(0,0,0,.05); overflow: hidden; }
          .home-table td { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 42px; padding: 9px 12px; text-align: right !important; white-space: normal; overflow: visible; text-overflow: clip; border-bottom: 1px solid #edf2f7; font-size: .88rem; }
          .home-table td:last-child { border-bottom: none; }
          .home-table td::before { content: attr(data-label); flex: 0 0 42%; color: #64748b; font-weight: 600; text-align: left; }
          .home-table td:nth-child(2) { text-align: right !important; }
          .home-table td > * { max-width: 58%; text-align: right; }
          .table-responsive { -webkit-overflow-scrolling: touch; }
        }
        #content-home .card { overflow: hidden; }
        #content-home .table-responsive { border-radius: 12px; }

        .rank-medal {
          display: inline-flex;
          align-items: center;
          justify-content: center;
          width: 28px;
          height: 28px;
          border-radius: 50%;
          font-weight: 700;
          font-size: 0.85rem;
        }
        .medal-1 { background: linear-gradient(135deg, #ffd700, #ffa500); color: #fff; box-shadow: 0 2px 5px rgba(255,165,0,0.4); }
        .medal-2 { background: linear-gradient(135deg, #c0c0c0, #a9a9a9); color: #fff; box-shadow: 0 2px 5px rgba(169,169,169,0.3); }
        .medal-3 { background: linear-gradient(135deg, #cd7f32, #8b4513); color: #fff; box-shadow: 0 2px 5px rgba(139,69,19,0.4); }
        .medal-other { background-color: #f1f5f9; color: #64748b; border: 1px solid #e2e8f0; }

        .weight-high { background-color: #1e3c72 !important; color: #ffffff !important; font-weight: 700 !important; font-size: 1.05rem !important; }
        .weight-med { background-color: #bcd2ee !important; color: #1e3c72 !important; font-weight: 700 !important; }
        .weight-low { background-color: #e6f2ff !important; color: #2a5298 !important; font-weight: 600 !important; }
        .weight-none { background-color: #f8fafc !important; color: #94a3b8 !important; }
        
        .summary-card {
          background: linear-gradient(135deg, #ffffff 0%, #f8fafc 100%);
          border-top: 4px solid #1e3c72;
          border-radius: 12px;
          box-shadow: 0 4px 10px rgba(0,0,0,0.06);
          padding: 18px;
          transition: transform 0.2s, box-shadow 0.2s;
        }
        .summary-card:hover { transform: translateY(-3px); box-shadow: 0 6px 15px rgba(0,0,0,0.1); }
      </style>
    </head>
    <body>

      <nav class="navbar navbar-expand-lg navbar-dark sticky-top">
        <div class="container-fluid">
          <a class="navbar-brand" href="#"><i class="bi bi-cpu-fill me-2"></i>ETF 籌碼大數據監控面板</a>
          <div class="d-flex align-items-center gap-2 ms-auto">
            <button class="btn navbar-tool-btn" id="btn-glossary" data-bs-toggle="modal" data-bs-target="#glossaryModal"><i class="bi bi-book me-1"></i>資料口徑與字典</button>
            <button class="btn navbar-tool-btn" id="tab-g" onclick="switchTab('content-g', 'tab-g')"><i class="bi bi-shield-bar-chart-fill me-1"></i>風險集中度</button>
            <button class="btn navbar-tool-btn" id="tab-i" onclick="switchTab('content-i', 'tab-i')"><i class="bi bi-clipboard2-check me-1"></i>資料品質</button>
          </div>
        </div>
      </nav>

      <!-- 資料口徑與治理字典 Modal -->
      <div class="modal fade" id="glossaryModal" tabindex="-1" aria-labelledby="glossaryModalLabel" aria-hidden="true">
        <div class="modal-dialog modal-lg modal-dialog-scrollable">
          <div class="modal-content">
            <div class="modal-header bg-primary text-white">
              <h5 class="modal-title fw-bold" id="glossaryModalLabel"><i class="bi bi-book me-2"></i>資料來源、計算口徑與名詞字典</h5>
              <button type="button" class="btn-close btn-close-white" data-bs-dismiss="modal" aria-label="關閉"></button>
            </div>
            <div class="modal-body small">
              <div class="alert alert-light border mb-3">
                <div><b>快照更新時間：</b><span id="glossaryUpdatedAt">-</span></div>
                <div class="mt-1"><b>主要資料來源：</b>Google Sheets（ETF History／代號／名稱）、臺灣證券交易所 MIS（即時市價／淨值／發行張數）、TWSE T86（三大法人）、TWSE TWT48U（除權息預告）、Yahoo Finance（含息還原股價 `adjclose`）、FinMind（個股 PER/PBR）。</div>
              </div>
              <table class="table table-sm table-bordered align-middle">
                <thead class="table-light"><tr><th style="width: 24%;">指標名稱</th><th style="width: 44%;">計算公式與口徑</th><th>資料來源與限制</th></tr></thead>
                <tbody>
                  <tr><td class="fw-bold">含息總報酬與年化報酬</td><td><code>(最新價 ÷ 基準日還原收盤價 adjclose - 1) × 100%</code>；240日年化採 <code>(1 + r)^(252/天數) - 1</code>。</td><td>當日報酬取證交所 MIS；5/20/60/240日及 YTD 取 Yahoo Finance <code>adjclose</code>（含除權息還原）。</td></tr>
                  <tr><td class="fw-bold">近一年配息殖利率（全站單一口徑）</td><td><code>近一年累積每股現金股利 ÷ 最新市價 × 100%</code></td><td>採 TWSE 配息統計；未配息或無紀錄者顯示「無資料」，不使用成分股殖利率替代。</td></tr>
                  <tr><td class="fw-bold">即時淨值與折溢價率</td><td><code>(市價 - 淨值) ÷ 淨值 × 100%</code></td><td>明確標示來源：<code>[官方/iNAV]</code> 為證交所 MIS 即時預估淨值；<code>[持股估算]</code> 為 <code>(Σ(持有股數×成分股價) ÷ 涵蓋權重%) ÷ 流通在外單位數</code>；<code>[市價代理]</code> 僅供參考。</td></tr>
                  <tr><td class="fw-bold">主動換股率（排除價格漂移）</td><td><code>Σ |固定期初價之新權重 − 期初權重| ÷ 2</code></td><td>以期初價格重估期末持股，消除股價漲跌造成的被動權重漂移；惟現有快照尚未扣除每日申贖股數影響。</td></tr>
                  <tr><td class="fw-bold">稅後與二代健保試算</td><td>單次配息總額 ≥ NT$20,000 扣 2.11% 補充保費；所得稅可選 8.5% 合併抵減（上限8萬）或 28% 分離課稅。</td><td><b>僅供估算</b>；尚未區分收益平準金（免稅）與股利所得比例，實際以投信發放通知為準。</td></tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>

      <div id="loading" class="loading-overlay">
        <div class="spinner-border text-primary" style="width: 3rem; height: 3rem;" role="status">
          <span class="visually-hidden">Loading...</span>
        </div>
      </div>

      <div class="alert alert-warning mx-3 mt-3 mb-0" id="historyDataWarning" style="display:none;">
        歷史 ETF 持股資料目前無法載入；請設定 Google 試算表憑證與共用權限。即時折溢價、除權息行事曆、三大法人及 ETF 資金流向頁仍可使用。
      </div>

      <div class="container-fluid py-4 px-md-5">
        <!-- 4 大任務導覽群組 -->
        <div class="nav-group-bar mb-2" id="navGroupBar" role="navigation" aria-label="功能群組">
          <button class="nav-group-btn active" data-group="overview" onclick="selectNavGroup('overview')"><i class="bi bi-compass me-1"></i>總覽與選股</button>
          <button class="nav-group-btn" data-group="single" onclick="selectNavGroup('single')"><i class="bi bi-pie-chart me-1"></i>單檔與個股</button>
          <button class="nav-group-btn" data-group="market" onclick="selectNavGroup('market')"><i class="bi bi-bar-chart-line me-1"></i>市場排行</button>
          <button class="nav-group-btn" data-group="trading" onclick="selectNavGroup('trading')"><i class="bi bi-bank me-1"></i>折溢價、配息與法人流向</button>
        </div>

        <ul class="nav nav-tabs mb-4" id="mainTabs" role="tablist">
          <li class="nav-item" data-group="overview">
            <button class="nav-link active" id="tab-home" onclick="switchTab('content-home', 'tab-home')"><i class="bi bi-house-door-fill me-2"></i>首頁</button>
          </li>
          <li class="nav-item" data-group="overview">
            <button class="nav-link" id="tab-l" onclick="switchTab('content-l', 'tab-l')"><i class="bi bi-compass-fill text-success me-2"></i>新手選 ETF</button>
          </li>
          <li class="nav-item" data-group="overview">
            <button class="nav-link" id="tab-f" onclick="switchTab('content-f', 'tab-f')"><i class="bi bi-ui-checks-grid me-2 text-primary"></i>ETF 智能組合篩選</button>
          </li>
          <li class="nav-item" data-group="single">
            <button class="nav-link" id="tab-a" onclick="switchTab('content-a', 'tab-a')"><i class="bi bi-pie-chart-fill me-2"></i>單檔 ETF 籌碼與持股</button>
          </li>
          <li class="nav-item" data-group="single">
            <button class="nav-link" id="tab-b" onclick="switchTab('content-b', 'tab-b')"><i class="bi bi-share-fill me-2"></i>個股籌碼分佈</button>
          </li>
          <li class="nav-item" data-group="single">
            <button class="nav-link" id="tab-e" onclick="switchTab('content-e', 'tab-e')"><i class="bi bi-arrow-left-right me-2"></i>ETF 交叉比較</button>
          </li>
          <li class="nav-item" data-group="market">
            <button class="nav-link" id="tab-c" onclick="switchTab('content-c', 'tab-c')"><i class="bi bi-globe me-2"></i>全市場異動總覽</button>
          </li>
          <li class="nav-item" data-group="market">
            <button class="nav-link" id="tab-d" onclick="switchTab('content-d', 'tab-d')"><i class="bi bi-fire me-2 text-danger"></i>市場熱度排行</button>
          </li>
          <li class="nav-item" data-group="market">
            <button class="nav-link" id="tab-k" onclick="switchTab('content-k', 'tab-k')"><i class="bi bi-trophy-fill text-warning me-2"></i>含息報酬與殖利率排名</button>
          </li>
          <li class="nav-item" data-group="trading">
            <button class="nav-link" id="tab-discount" onclick="switchTab('content-discount', 'tab-discount')"><i class="bi bi-speedometer2 text-danger me-2"></i>ETF 折溢價監控</button>
          </li>
          <li class="nav-item" data-group="trading">
            <button class="nav-link" id="tab-dividend" onclick="switchTab('content-dividend', 'tab-dividend')"><i class="bi bi-calendar-event text-warning me-2"></i>除權息與配息行事曆</button>
          </li>
          <li class="nav-item" data-group="trading">
            <button class="nav-link" id="tab-institutional" onclick="switchTab('content-institutional', 'tab-institutional')"><i class="bi bi-bank text-info me-2"></i>三大法人買賣超日報</button>
          </li>
          <li class="nav-item" data-group="trading">
            <button class="nav-link" id="tab-industry" onclick="switchTab('content-industry', 'tab-industry')"><i class="bi bi-bar-chart-steps text-warning me-2"></i>個股產業法人買賣超</button>
          </li>
          <li class="nav-item" data-group="trading">
            <button class="nav-link" id="tab-flow" onclick="switchTab('content-flow', 'tab-flow')"><i class="bi bi-cash-stack text-success me-2"></i>ETF 規模與申贖流向</button>
          </li>
        </ul>

        <div id="tabsContent">
          <!-- 首頁 Tab -->
          <div class="custom-tab-content active" id="content-home">
            <div class="card px-3 py-2 mb-3">
              <div class="d-flex align-items-center gap-3 flex-wrap">
                <span class="category-filter-label">ETF 分類</span>
                <div class="category-tabs" id="homeCategoryTabs">
                  <button class="category-tab active" data-category="all" onclick="setHomeCategory('all', this)">全部</button>
                  <button class="category-tab tab-active" data-category="主動型" onclick="setHomeCategory('主動型', this)">主動型</button>
                  <button class="category-tab tab-dividend" data-category="高息型" onclick="setHomeCategory('高息型', this)">高息型</button>
                  <button class="category-tab tab-theme" data-category="主題型" onclick="setHomeCategory('主題型', this)">主題型</button>
                  <button class="category-tab tab-overseas" data-category="海外型" onclick="setHomeCategory('海外型', this)">海外型</button>
                  <button class="category-tab tab-market" data-category="市值型" onclick="setHomeCategory('市值型', this)">市值型</button>
                  <button class="category-tab tab-bond" data-category="債券型" onclick="setHomeCategory('債券型', this)">債券型</button>
                  <button class="category-tab tab-leveraged" data-category="槓桿反向" onclick="setHomeCategory('槓桿反向', this)">槓桿反向</button>
                  <button class="category-tab tab-futures" data-category="期貨型" onclick="setHomeCategory('期貨型', this)">期貨型</button>
                </div>
                <span id="appUpdatedAt" class="small text-muted ms-auto">資料快照更新：無資料</span>
              </div>
            </div>
            <div class="row g-3 mb-3" id="categorySummary"></div>
            <div class="card p-3 mb-3 border-start border-primary border-4">
              <div class="fw-bold text-primary mb-2"><i class="bi bi-stars me-2"></i>Gemini ETF／個股買賣方向分析</div>
              <div id="geminiInsightText" class="small text-secondary" style="white-space: pre-line;">分析載入中…</div>
              <div class="small text-muted mt-2">分析僅根據目前持股異動資料產生，不代表投資建議。</div>
            </div>
            <div class="card p-3 mb-3">
              <div class="row g-2 align-items-center">
                <div class="col-md-5"><input id="homeEtfSearch" class="form-control" placeholder="搜尋 ETF 代號或名稱" oninput="applyHomeFilters()"></div>
                <div class="col-md-3">
                  <select id="homeSortSelect" class="form-select" onchange="applyHomeFilters()">
                    <option value="default">依預設順序</option>
                    <option value="changeDesc">漲幅由高至低</option>
                    <option value="changeAsc">跌幅由高至低</option>
                    <option value="priceDesc">現價由高至低</option>
                    <option value="name">名稱排序</option>
                  </select>
                </div>
                <div class="col-md-4 text-muted small" id="homeFilterStatus">顯示全部 ETF</div>
              </div>
            </div>
            <div class="card p-0">
              <div class="table-responsive home-table-responsive">
                <table class="table home-table align-middle">
                  <thead>
                    <tr>
                      <th>ETF代號</th>
                      <th>ETF名稱</th>
                      <th>分類</th>
                      <th>現價</th>
                      <th>漲跌幅</th>
                      <th title="優先使用證交所 MIS 即時預估淨值，無資料時才使用成分股估算值，並明確標示來源">即時淨值 (來源)</th>
                      <th title="折溢價率 = (市價 - 淨值) ÷ 淨值 × 100%">折溢價(%)</th>
                      <th>狀態</th>
                      <th>資產規模(億)</th>
                      <th title="成分股本益比依持股權重加權計算">加權本益比</th>
                      <th title="成分股股淨比依持股權重加權計算">加權股淨比</th>
                    </tr>
                  </thead>
                  <tbody id="homeTableBody"></tbody>
                </table>
              </div>
              <div class="small text-muted px-3 pb-3">* 淨值來源明確區分：<span class="nav-source-badge nav-src-official">官方/iNAV</span> 證交所 MIS 即時估計淨值；<span class="nav-source-badge nav-src-est">持股估算</span> <code>NAV_est＝(Σ(持有股數×成分股價)÷涵蓋權重%)÷流通在外單位數</code>；<span class="nav-source-badge nav-src-proxy">市價代理</span> 僅以市價暫代，不等同基金公司公告淨值。</div>
            </div>
          </div>
          <!-- 主動型經理人共識雷達 Tab -->
          <div class="custom-tab-content" id="content-g">
            <div id="riskPageIntro" class="card p-4 bg-light border-0 mb-4">
              <h4 class="fw-bold text-dark mb-1"><i class="bi bi-shield-bar-chart-fill text-info me-2"></i>ETF 風險與集中度診斷</h4>
              <div class="small text-muted">以最新持股資料衡量 ETF 的前十大集中度、成分股數量與產業分散程度，協助判斷組合風險。</div>
            </div>
            <div class="row g-3 mb-4" id="riskKpiCards"></div>
            <div class="card p-3 mb-4" id="riskRankingCard">
              <div class="d-flex justify-content-between align-items-center mb-2">
                <span class="fw-bold text-secondary">集中度與分散度排行</span>
                <select id="riskCategoryFilter" class="form-select form-select-sm" style="max-width: 180px;" onchange="renderRiskAnalysis()">
                  <option value="all">全部分類</option>
                  <option value="主動型">主動型</option><option value="高息型">高息型</option>
                  <option value="主題型">主題型</option><option value="海外型">海外型</option><option value="市值型">市值型</option>
                  <option value="債券型">債券型</option><option value="槓桿反向">槓桿反向</option><option value="期貨型">期貨型</option>
                </select>
              </div>
              <div class="table-responsive" style="max-height: 620px; overflow: auto;">
                <table class="table table-hover align-middle">
                  <thead><tr><th>ETF</th><th>分類</th><th class="text-end">有效成分股</th><th class="text-end">前十大權重</th><th class="text-end">近一期持股方向</th><th>風險提示</th></tr></thead>
                  <tbody id="riskRankingBody"></tbody>
                </table>
              </div>
            </div>
            <div class="card p-3 mb-4 border-start border-primary border-4">
              <div class="fw-bold text-primary mb-2">Gemini 風險解讀</div>
              <div id="geminiRiskInsight" class="small text-secondary" style="white-space: pre-line;">分析載入中…</div>
            </div>
            <div id="legacyRadarPanel" style="display:none;">
            <div class="card p-3 mb-4 bg-light border">
              <div class="d-flex justify-content-between align-items-center mb-2">
                <div class="fw-bold text-dark"><i class="bi bi-check2-square me-1"></i>選取欲納入共識雷達分析範疇的主動式 ETF（預設全不選）：</div>
                <div>
                  <button class="btn btn-sm btn-outline-primary me-2" onclick="selectAllRadar()"><i class="bi bi-check-all me-1"></i>全選</button>
                  <button class="btn btn-sm btn-outline-secondary" onclick="clearAllRadar()"><i class="bi bi-x-square me-1"></i>全不選</button>
                </div>
              </div>
              <div class="d-flex align-items-center gap-2 mb-2">
                <span class="category-filter-label">雷達類別</span>
                <select id="radarCategoryFilter" class="form-select form-select-sm" style="max-width: 180px;" onchange="filterRadarByCategory()">
                  <option value="all">全部主動型</option>
                  <option value="主動型">主動型</option>
                </select>
              </div>
              <div class="d-flex flex-wrap gap-3 p-3 bg-white border rounded" id="radarCheckboxContainer"></div>
              
              <div class="row align-items-center g-3 mt-2">
                <div class="col-md-4">
                  <label class="form-label fw-bold text-secondary"><i class="bi bi-calendar-range me-1"></i>共識觀測時間區間</label>
                  <select id="radarRangeType" class="form-select" onchange="toggleRadarCustomDates()">
                    <option value="1" selected>昨日變動 (1日區間)</option>
                    <option value="5">週變動 (5日區間)</option>
                    <option value="20">月變動 (20日區間 / 月線對齊)</option>
                    <option value="custom">自訂觀測區間</option>
                  </select>
                </div>
                <div class="col-md-5" id="radarCustomDateGroup" style="display: none;">
                  <div class="row">
                    <div class="col-6">
                      <label class="form-label small text-muted">基準舊日期 (YYYY-MM-DD)</label>
                      <input type="text" id="radarStartDate" class="form-control" placeholder="如: 2024-01-02">
                    </div>
                    <div class="col-6">
                      <label class="form-label small text-muted">比較新日期 (YYYY-MM-DD)</label>
                      <input type="text" id="radarEndDate" class="form-control" placeholder="如: 2024-01-20">
                    </div>
                  </div>
                </div>
                <div class="col-md-3 pt-md-4">
                  <button class="btn btn-primary w-100" onclick="calculateRadarConsensus()"><i class="bi bi-arrow-repeat me-1"></i>重新計算經理人共識</button>
                </div>
              </div>
            </div>
            <div class="row g-3 mb-4" id="radarSummaryCards"></div>
            <div class="alert alert-light border small text-secondary" id="radarDirectionSummary">請先選取主動型 ETF，再計算共識方向。</div>
            
            <div class="row g-4">
              <div class="col-md-6">
                <div class="card border-0 shadow-sm rounded-4">
                  <div class="card-header bg-white text-danger py-3 d-flex justify-content-between align-items-center">
                    <span><i class="bi bi-award-fill me-2"></i>🏆 黃金共識股 (最多主動型 ETF 同時加碼)</span>
                    <span class="badge bg-danger-subtle text-danger small">股數淨增動向 > 0</span>
                  </div>
                  <div class="table-responsive" style="max-height: 550px;">
                    <table class="table table-hover align-middle">
                      <thead>
                        <tr>
                          <th>股票標的</th>
                          <th class="text-end" style="width: 150px;">共識比例 / 家數</th>
                          <th class="px-4">詳細加碼主要陣容</th>
                        </tr>
                      </thead>
                      <tbody id="radarGoldBody"></tbody>
                    </table>
                  </div>
                </div>
              </div>
              
              <div class="col-md-6">
                <div class="card border-0 shadow-sm rounded-4">
                  <div class="card-header bg-white text-muted py-3 d-flex justify-content-between align-items-center">
                    <span><i class="bi bi-exclamation-triangle-fill me-2 text-warning"></i>⚠️ 避險警示股 (最多主動型 ETF 同時減持/剔除)</span>
                    <span class="badge bg-secondary-subtle text-dark small">股數淨減動向 &lt; 0 或移除</span>
                  </div>
                  <div class="table-responsive" style="max-height: 550px;">
                    <table class="table table-hover align-middle">
                      <thead>
                        <tr>
                          <th>股票標的</th>
                          <th class="text-end" style="width: 150px;">警示比例 / 家數</th>
                          <th class="px-4">詳細減持主要陣容</th>
                        </tr>
                      </thead>
                      <tbody id="radarWarningBody"></tbody>
                    </table>
                  </div>
                </div>
              </div>
            </div>
            </div>
          </div>
          
          <!-- 單檔 ETF 籌碼與持股 Tab -->
          <div class="custom-tab-content" id="content-a">
            <div class="row g-4">
              <div class="col-lg-3">
                <div class="card p-3 sticky-top" style="top: 80px;">
                  <div class="fw-bold text-secondary mb-2"><i class="bi bi-search me-1"></i>選取觀測 ETF</div>
                  <select id="etfCategoryFilter" class="form-select form-select-sm mb-3" onchange="filterEtfListByCategory()">
                    <option value="all">全部分類</option>
                    <option value="主動型">主動型</option>
                    <option value="高息型">高息型</option>
                    <option value="主題型">主題型</option>
                    <option value="海外型">海外型</option>
                    <option value="市值型">市值型</option>
                    <option value="債券型">債券型</option>
                    <option value="槓桿反向">槓桿反向</option>
                    <option value="期貨型">期貨型</option>
                  </select>
                  <input id="etfListSearch" class="form-control form-control-sm mb-3" placeholder="搜尋 ETF 代號或名稱" oninput="filterEtfListByCategory()">
                  <div class="list-group etf-list-group" id="etfListGroup"></div>
                </div>
              </div>
              
              <div class="col-lg-9">
                <div id="etfTitleContainer" style="display: none;">
                  <div class="etf-title-display">
                    <span id="txtEtfCode" class="badge bg-primary me-2 font-monospace"></span>
                    <span id="txtEtfName"></span>
                    <span id="txtUpdateDate" class="update-date-text"></span>
                  </div>
                </div>
                <div id="etfSpecialRiskBanner" class="mb-3" style="display: none;"></div>
                <div class="card p-3 mb-3">
                  <div class="row g-2 align-items-center">
                    <div class="col-md-5"><input id="holdingSearchInput" class="form-control" placeholder="搜尋成分股代號或名稱" oninput="renderStockTable()"></div>
                    <div class="col-md-7 text-end">
                      <button class="btn btn-outline-secondary btn-sm" onclick="downloadTableCsv('stockTableBody', 'etf_holdings.csv')">下載成分股</button>
                      <button class="btn btn-outline-secondary btn-sm" onclick="downloadTableCsv('assetTableBody', 'etf_non_stock_assets.csv')">下載其他資產</button>
                    </div>
                  </div>
                </div>
                
                <div class="row g-3 mb-4">
                  <div class="col-6 col-md">
                    <div class="meta-card" style="border-left-color: #3182ce;">
                      <div class="meta-label">市價</div>
                      <div class="meta-value" id="metaMarketPrice">無資料</div>
                    </div>
                  </div>
                  <div class="col-6 col-md">
                    <div class="meta-card" style="border-left-color: #2563eb;" title="優先使用證交所估計值；缺值時使用持股加權估算或市價代理">
                      <div class="meta-label">預估淨值</div>
                      <div class="meta-value text-primary" id="metaEstimatedNav">無資料</div>
                      <div class="mt-1" id="metaEstimatedNavSource"></div>
                    </div>
                  </div>
                  <div class="col-6 col-md">
                    <div class="meta-card" style="border-left-color: #e53e3e;">
                      <div class="meta-label">漲跌</div>
                      <div class="meta-value" id="metaChange">無資料</div>
                    </div>
                  </div>
                  <div class="col-6 col-md">
                    <div class="meta-card" style="border-left-color: #dd6b20;">
                      <div class="meta-label">成交量</div>
                      <div class="meta-value" id="metaVolume">無資料</div>
                    </div>
                  </div>
                  <div class="col-6 col-md">
                    <div class="meta-card" style="border-left-color: #319795;">
                      <div class="meta-label">台股加權平均本益比</div>
                      <div class="meta-value text-teal" id="metaWeightedPer">無資料</div>
                    </div>
                  </div>
                  <div class="col-6 col-md">
                    <div class="meta-card" style="border-left-color: #805ad5;">
                      <div class="meta-label">台股加權平均股淨比</div>
                      <div class="meta-value text-purple" id="metaWeightedPbr">無資料</div>
                    </div>
                  </div>
                  <div class="col-6 col-md">
                    <div class="meta-card" style="border-left-color: #d53f8c;">
                      <div class="meta-label">前十大持股權重</div>
                      <div class="meta-value" id="metaTop10Weight">無資料</div>
                    </div>
                  </div>
                  <div class="col-6 col-md">
                    <div class="meta-card" style="border-left-color: #718096;">
                      <div class="meta-label">有效成分股數</div>
                      <div class="meta-value" id="metaHoldingCount">無資料</div>
                    </div>
                  </div>
                </div>

                <!-- 即時折溢價、規模、流向與法人籌碼卡片 -->
                <div class="card p-3 mb-4 border-start border-danger border-4 shadow-sm" id="etfMarketSummaryCard">
                  <div class="d-flex justify-content-between align-items-center mb-2">
                    <span class="fw-bold text-dark"><i class="bi bi-activity text-danger me-2"></i>即時折溢價、規模流向與法人買賣超</span>
                    <span class="badge bg-light text-secondary border" id="etfMarketSourceBadge">證交所即時數據</span>
                  </div>
                  <div class="row g-2 text-center">
                    <div class="col-6 col-md-3">
                      <div class="p-2 border rounded bg-light">
                        <div class="small text-muted">即時折溢價</div>
                        <div class="fw-bold fs-6 mt-1" id="metaEtfDiscount">無資料</div>
                        <div class="small mt-1" id="metaEtfDiscountBadge">無資料</div>
                      </div>
                    </div>
                    <div class="col-6 col-md-3">
                      <div class="p-2 border rounded bg-light">
                        <div class="small text-muted">資產規模 (AUM)</div>
                        <div class="fw-bold fs-6 mt-1 text-primary" id="metaEtfAum">無資料</div>
                        <div class="small text-muted mt-1" id="metaEtfTotalLots">無資料</div>
                      </div>
                    </div>
                    <div class="col-6 col-md-3">
                      <div class="p-2 border rounded bg-light">
                        <div class="small text-muted">單日資金流向</div>
                        <div class="fw-bold fs-6 mt-1" id="metaEtfNetFlow">無資料</div>
                        <div class="small text-muted mt-1" id="metaEtfChangeLots">無資料</div>
                      </div>
                    </div>
                    <div class="col-6 col-md-3">
                      <div class="p-2 border rounded bg-light">
                        <div class="small text-muted">三大法人買賣超 (張)</div>
                        <div class="fw-bold fs-6 mt-1" id="metaEtfInstitutional">無資料</div>
                        <div class="small text-muted mt-1" id="metaEtfInstDetail">無資料</div>
                      </div>
                    </div>
                  </div>
                  <div id="etfDividendAlert" class="mt-2" style="display:none;"></div>
                </div>

                <!-- 配息稅後與二代健保試算器 (純前端，僅供估算) -->
                <div class="card p-3 mb-4 border-start border-success border-4 shadow-sm" id="etfTaxCalculatorCard">
                  <div class="d-flex justify-content-between align-items-center flex-wrap gap-2 mb-2">
                    <span class="fw-bold text-success"><i class="bi bi-calculator me-2"></i>配息稅後與二代健保試算器</span>
                    <span class="badge bg-warning-subtle text-dark border border-warning-subtle">僅供估算</span>
                  </div>
                  <div class="row g-2 align-items-end">
                    <div class="col-6 col-md-3">
                      <label for="calcSharesInput" class="form-label small fw-bold mb-1">持有股數 (1張=1000股)</label>
                      <input type="number" id="calcSharesInput" class="form-control form-control-sm" value="10000" min="0" step="1000" oninput="calculateDividendTax()">
                    </div>
                    <div class="col-6 col-md-3">
                      <label for="calcDivPerShare" class="form-label small fw-bold mb-1">單次每股現金股利 (元)</label>
                      <input type="number" id="calcDivPerShare" class="form-control form-control-sm" value="0.5" min="0" step="0.01" oninput="calculateDividendTax()">
                    </div>
                    <div class="col-12 col-md-3">
                      <label for="calcTaxMode" class="form-label small fw-bold mb-1">所得稅申報方式</label>
                      <select id="calcTaxMode" class="form-select form-select-sm" onchange="calculateDividendTax()">
                        <option value="credit_5">合併課稅 5% (含8.5%抵減)</option>
                        <option value="credit_12">合併課稅 12% (含8.5%抵減)</option>
                        <option value="credit_20">合併課稅 20% (含8.5%抵減)</option>
                        <option value="flat_28">分離課稅 28%</option>
                        <option value="none">暫不計入所得稅</option>
                      </select>
                    </div>
                    <div class="col-12 col-md-3">
                      <div class="p-2 bg-light border rounded text-center">
                        <div class="small text-muted">預估稅後實領</div>
                        <div class="fw-bold text-success fs-6" id="calcNetResult">NT$ 0</div>
                      </div>
                    </div>
                  </div>
                  <div class="small text-muted mt-2" id="calcBreakdownText">請輸入股數與配息金額進行試算。</div>
                </div>
                <div class="card p-3 mb-4 border-start border-primary border-4">
                  <div class="fw-bold text-primary mb-2">Gemini 單檔 ETF 分析</div>
                  <div id="geminiEtfInsight" class="small text-secondary" style="white-space: pre-line;">分析載入中…</div>
                </div>

                <!-- 單檔經理人風格與持股診斷卡片 -->
                <div class="card mb-4 border-start border-primary border-4 shadow-sm" id="diagnosticCard" style="display:none;">
                  <div class="card-header bg-white font-weight-bold text-dark"><i class="bi bi-clipboard-pulse text-primary me-2"></i>經理人投資風格與持股診斷</div>
                  <div class="card-body">
                    <div class="row g-3 text-center mb-3">
                      <div class="col-md-4 border-end">
                        <div class="text-muted small mb-1">主動換股率 (已排除價格漂移)</div>
                        <div class="fs-3 fw-bold text-primary font-monospace" id="txtTurnoverRate">0.00%</div>
                        <div class="small text-muted" id="txtRawTurnoverNote"></div>
                        <div class="mt-1"><span class="badge" id="badgeStyleTag">風格讀取中</span></div>
                      </div>
                      <div class="col-md-4 border-end">
                        <div class="text-muted small mb-1">診斷時間區間差值</div>
                        <div class="small text-secondary font-monospace fw-bold" id="txtDiagnosticInterval">-</div>
                      </div>
                      <div class="col-md-4 text-start">
                        <div class="text-muted small fw-bold mb-1">計算公式與口徑說明</div>
                        <div class="small text-secondary" id="txtTurnoverFormula">主動換股率 = Σ|固定期初價之新權重 − 期初權重| ÷ 2；以期初價格重估持股，消除期間漲跌造成的自然漂移。</div>
                      </div>
                    </div>
                    
                    <div class="row g-3 mb-3">
                      <div class="col-md-6">
                        <div class="p-2 border rounded bg-light" style="max-height: 200px; overflow-y:auto;">
                          <div class="fw-bold text-danger small border-bottom pb-1 mb-2"><i class="bi bi-shield-lock-fill me-1"></i>核心持股 (最新權重≥4% & 歷史出現率≥80%)</div>
                          <div class="d-flex flex-wrap gap-1" id="boxCoreList"></div>
                        </div>
                      </div>
                      <div class="col-md-6">
                        <div class="p-2 border rounded bg-light" style="max-height: 200px; overflow-y:auto;">
                          <div class="fw-bold text-info small border-bottom pb-1 mb-2"><i class="bi bi-rocket-takeoff-fill me-1"></i>衛星波段持股 (最新權重&lt;2% & 歷史出現率&lt;40%)</div>
                          <div class="d-flex flex-wrap gap-1" id="boxSatelliteList"></div>
                        </div>
                      </div>
                    </div>
                    
                    <div id="diagResultTextContainer" class="border-top pt-3 mt-3"></div>
                    
                    <div class="alert alert-secondary mb-0 py-2 px-3 mt-3 small border-0" style="background-color: #f8fafc; color: #64748b;">
                      <div class="row g-2">
                        <div class="col-md-6"><i class="bi bi-info-circle-fill me-1 text-primary"></i><b>顯著加碼標準：</b>異動股數增加且權重變動大於該規模的 0.5%。</div>
                        <div class="col-md-6"><i class="bi text-warning"></i><b>申贖限制說明：</b>本換股率已排除價格漂移，惟現行快照尚未扣除每日申贖股數影響。</div>
                      </div>
                    </div>
                  </div>
                </div>

                <div class="card mb-4" id="etfHoldingChangeChartCard">
                  <div class="card-header text-primary d-flex justify-content-between align-items-center flex-wrap gap-2">
                    <span><i class="bi bi-graph-up-arrow me-2"></i>ETF 持股變化與個股收盤價</span>
                    <div class="d-flex gap-2">
                      <select id="etfChartStockSelect" class="form-select form-select-sm" onchange="renderEtfHoldingChangeChart()" style="min-width: 190px;">
                        <option value="">請先選擇個股</option>
                      </select>
                      <select id="etfChartRangeSelect" class="form-select form-select-sm" onchange="renderEtfHoldingChangeChart()" style="width: 105px;">
                        <option value="20">近 20 日</option>
                        <option value="60">近 60 日</option>
                        <option value="120">近 120 日</option>
                        <option value="all">全期間</option>
                      </select>
                    </div>
                  </div>
                  <div class="card-body">
                    <div class="etf-change-chart-wrap"><canvas id="etfHoldingChangeChart"></canvas></div>
                    <div id="etfChartSummary" class="small text-muted mt-2">選擇個股後顯示持股股數、收盤價與平均成交價。</div>
                  </div>
                </div>
                
                <div class="row g-3">
                  <div class="col-lg-7">
                    <div class="card h-100">
                      <div class="card-header text-primary d-flex justify-content-between align-items-center">
                        <span><i class="bi bi-list-stars me-2"></i>最新成分股持股明細</span>
                        <div id="selectedIndustryDisplayContainer"></div>
                      </div>
                      <div class="table-responsive" style="max-height: 700px;">
                        <table class="table table-hover align-middle">
                          <thead>
                            <tr>
                              <th>股票代號</th>
                              <th>股票名稱</th>
                              <th class="text-end">持股權重</th>
                              <th class="text-end">持股股數</th>
                              <th class="text-end">本益比</th>
                              <th class="text-end">股淨比</th>
                            </tr>
                          </thead>
                          <tbody id="stockTableBody"></tbody>
                        </table>
                      </div>
                    </div>
                  </div>
                  
                  <div class="col-lg-5">
                    <div class="card mb-3">
                      <div class="card-header text-primary"><i class="bi bi-pie-chart me-2"></i>成分股產業別分佈 (點擊區塊或圖例可篩選)</div>
                      <div class="card-body" style="position: relative; height: 320px;">
                        <canvas id="industryPieChart"></canvas>
                      </div>
                    </div>

                    <div class="card">
                      <div class="card-header text-secondary"><i class="bi bi-cash-coin me-2"></i>非股票資產項目</div>
                      <div class="table-responsive" style="max-height: 350px;">
                        <table class="table table-hover align-middle">
                          <thead>
                            <tr><th>資產代號</th><th>資產項目</th><th class="text-end">權重</th><th>資產價值(股)</th></tr>
                          </thead>
                          <tbody id="assetTableBody"></tbody>
                        </table>
                      </div>
                    </div>
                  </div>
                </div>
                
                <div class="card p-3 mb-4 mt-4 bg-light border">
                  <div class="row align-items-center g-3">
                    <div class="col-md-4">
                      <label class="form-label fw-bold text-dark"><i class="bi bi-calendar-range me-1"></i>籌碼比較天數 / 範圍</label>
                      <select id="rangeType" class="form-select" onchange="toggleCustomDates()">
                        <option value="1" selected>昨日比較 (1日變動)</option>
                        <option value="5">週變動比較 (5日變動)</option>
                        <option value="20">月變動比較 (20日區間 / 月線對齊)</option>
                        <option value="custom">自訂指定雙日期區間</option>
                      </select>
                    </div>
                    <div class="col-md-5" id="customDateGroup" style="display: none;">
                      <div class="row">
                        <div class="col-6">
                          <label class="form-label small text-muted">基準舊日期 (YYYY-MM-DD)</label>
                          <input type="text" id="startDateInput" class="form-control" placeholder="如: 2024-01-02">
                        </div>
                        <div class="col-6">
                          <label class="form-label small text-muted">比較新日期 (YYYY-MM-DD)</label>
                          <input type="text" id="endDateInput" class="form-control" placeholder="如: 2024-01-09">
                        </div>
                      </div>
                    </div>
                    <div class="col-md-3 pt-md-4">
                      <button class="btn btn-primary w-100" onclick="refreshCurrentEtf()"><i class="bi bi-arrow-repeat me-1"></i>重新計算籌碼增減</button>
                    </div>
                  </div>
                </div>
                
                <!-- 成分股經理人籌碼異動明細表格 (已修正排序與動向) -->
                <div class="card">
                  <div class="card-header text-dark bg-white d-flex justify-content-between align-items-center py-3">
                    <span class="fw-bold"><i class="bi bi-arrow-left-right me-2 text-primary"></i>成分股經理人籌碼異動明細</span>
                    <span class="badge bg-light text-secondary border fw-normal">依新增 ➔ 加碼 ➔ 減持 ➔ 剔除排序，並依變動股數排列</span>
                  </div>
                  <div class="table-responsive">
                    <table class="table table-hover align-middle">
                      <thead>
                        <tr>
                          <th>股票標的</th>
                          <th>異動屬性</th>
                          <th class="text-end">股數 / 股數增減變動 (權重異動)</th>
                          <th class="px-4">經理人連續操作動向</th>
                        </tr>
                      </thead>
                      <tbody id="changeTableBody"></tbody>
                    </table>
                  </div>
                </div>
              </div>
            </div>
          </div>
          
          <!-- 個股籌碼分佈 Tab -->
          <div class="custom-tab-content" id="content-b">
            <div class="card p-4 bg-light mb-4">
              <div class="row align-items-center g-3" style="position: relative;">
                <div class="col-md-6" style="position: relative;">
                  <label class="form-label fw-bold text-dark fs-5"><i class="bi bi-search me-1 text-primary"></i>搜尋單一上市櫃股票 (台股/美股)</label>
                  <input type="text" id="stockSearchInput" class="form-control form-control-lg" placeholder="請輸入股票名稱或代號 (如: NVDA 或 2330)" onkeyup="searchStockSuggestions(this.value, 'searchSuggestions', 'stockSearchInput', false)">
                  <div id="searchSuggestions" class="suggestion-box" style="display: none;"></div>
                </div>
                <div class="col-md-3">
                  <label class="form-label fw-bold text-secondary">ETF 類別篩選</label>
                  <select id="stockCategoryFilter" class="form-select" onchange="filterStockDistributionByCategory()">
                    <option value="all">全部分類（統計所有 ETF）</option>
                    <option value="主動型">主動型</option>
                    <option value="高息型">高息型</option>
                    <option value="主題型">主題型</option>
                    <option value="海外型">海外型</option>
                    <option value="市值型">市值型</option>
                    <option value="債券型">債券型</option>
                    <option value="槓桿反向">槓桿反向</option>
                    <option value="期貨型">期貨型</option>
                  </select>
                </div>
                <div class="col-md-2">
                  <label class="form-label fw-bold text-secondary">比較區間</label>
                  <select id="stockChangeRange" class="form-select">
                    <option value="1" selected>前一交易日</option>
                    <option value="5">週變動比較（前 5 個交易日）</option>
                    <option value="20">月變動比較（前 20 個交易日）</option>
                  </select>
                </div>
                <div class="col-md-1 pt-md-4">
                  <button class="btn btn-primary btn-lg w-100" onclick="searchStockDistribution()"><i class="bi bi-pie-chart me-1"></i>分析分佈</button>
                </div>
              </div>
            </div>
            
            <div id="stockResultContainer" style="display: none;">
              <div class="row g-3 mb-4" id="stockCategorySummary"></div>
              <div class="row g-3 mb-4" id="stockInsightCards"></div>
              <div class="card p-3 mb-4 border-start border-success border-4">
                <div class="fw-bold text-success mb-2">Gemini 個股籌碼方向分析</div>
                <div id="geminiStockInsight" class="small text-secondary" style="white-space: pre-line;">分析載入中…</div>
              </div>
              <div class="card mb-4">
                <div class="card-header text-success"><i class="bi bi-pie-chart me-2"></i>各分類合計持有比例（點擊圖例可篩選）</div>
                <div class="card-body" style="position: relative; height: 280px;"><canvas id="stockCategoryPieChart"></canvas></div>
              </div>
              <div class="row g-4">
                <div class="col-md-4">
                  <div class="card p-4 text-center mb-4">
                    <h5 class="text-muted mb-2">觀測目標</h5>
                    <h2 class="fw-bold text-primary mb-3" id="resStockTitle">-</h2>
                    <div class="row g-2 mt-2">
                      <div class="col-6">
                        <div class="p-2 border rounded bg-light">
                          <div class="small text-muted">全市場聯動屬性</div>
                          <div class="fw-bold fs-5 mt-1" id="trendStockStatus">-</div>
                        </div>
                      </div>
                      <div class="col-6">
                        <div class="p-2 border rounded bg-light">
                          <div class="small text-muted">區間淨加減持</div>
                          <div class="fw-bold fs-5 mt-1 text-danger" id="trendStockTotalVol">-</div>
                        </div>
                      </div>
                      <div class="col-12">
                        <div class="p-2 border rounded bg-light">
                          <div class="small text-muted">所有 ETF 合計持有股數</div>
                          <div class="fw-bold fs-5 mt-1 text-primary" id="trendStockTotalHolding">-</div>
                        </div>
                      </div>
                    </div>
                  </div>

                  <!-- 個股三大法人買賣超與除權息預告卡片 -->
                  <div class="card mb-4" id="stockInstitutionalCard" style="display: none;">
                    <div class="card-header bg-white text-info fw-bold d-flex justify-content-between align-items-center">
                      <span><i class="bi bi-bank me-2"></i>三大法人買賣超動態 (TWSE T86)</span>
                      <span class="badge bg-light text-secondary border" id="stockInstDate">-</span>
                    </div>
                    <div class="card-body p-3">
                      <div class="row g-2 text-center">
                        <div class="col-6">
                          <div class="p-2 border rounded bg-light">
                            <div class="small text-muted">外資買賣超</div>
                            <div class="fw-bold fs-6 mt-1" id="stockForeignLots">-</div>
                          </div>
                        </div>
                        <div class="col-6">
                          <div class="p-2 border rounded bg-light">
                            <div class="small text-muted">投信買賣超</div>
                            <div class="fw-bold fs-6 mt-1" id="stockTrustLots">-</div>
                          </div>
                        </div>
                        <div class="col-6">
                          <div class="p-2 border rounded bg-light">
                            <div class="small text-muted">自營商買賣超</div>
                            <div class="fw-bold fs-6 mt-1" id="stockDealerLots">-</div>
                          </div>
                        </div>
                        <div class="col-6">
                          <div class="p-2 border rounded bg-light">
                            <div class="small text-muted">三大法人合計</div>
                            <div class="fw-bold fs-6 mt-1" id="stockTotalLots">-</div>
                          </div>
                        </div>
                      </div>
                      <div id="stockDividendAlert" class="mt-2 text-start" style="display:none;"></div>
                    </div>
                  </div>

                  <div class="alert alert-info small mb-4" id="stockExternalDataNotice" style="display:none;">
                    此標的目前沒有 ETF 持股歷史資料；以下顯示爬蟲取得的法人買賣超與除權息資訊。
                  </div>

                  <div class="card">
                    <div class="card-header text-dark d-flex justify-content-between align-items-center"><span><i class="bi bi-layer-forward me-2 text-warning"></i>各大 ETF 基金對此股票之籌碼調整明細</span><button class="btn btn-outline-secondary btn-sm" onclick="downloadTableCsv('stockDistBody', 'stock_etf_changes.csv')">下載異動</button></div>
                    <div class="table-responsive">
                      <table class="table table-hover align-middle">
                        <thead>
                          <tr><th>持有之 ETF</th><th>區間籌碼增減變動 (股數)</th></tr>
                        </thead>
                        <tbody id="stockDistBody"></tbody>
                      </table>
                    </div>
                  </div>
                </div>
                
                <div class="col-md-8">
                  <div class="card">
                    <div class="card-header text-primary d-flex justify-content-between align-items-center"><span><i class="bi bi-grid-3x3-gap-fill me-2"></i>該個股目前被哪些 ETF 所持有？（依持股權重排行）</span><button class="btn btn-outline-secondary btn-sm" onclick="downloadTableCsv('stockDistBody2', 'stock_etf_holders.csv')">下載持有清單</button></div>
                    <div class="table-responsive">
                      <table class="table align-middle">
                        <thead>
                          <tr><th>持有之 ETF 代號</th><th>持有之 ETF 名稱</th><th class="text-end">持股權重比例</th><th class="text-end">持有股數</th></tr>
                        </thead>
                        <tbody id="stockDistBody2"></tbody>
                      </table>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
          
          <!-- ETF 智能組合篩選 Tab -->
          <div class="custom-tab-content" id="content-f">
            <div class="card p-4 bg-light border-0 shadow-sm rounded-4 mb-4">
              <h4 class="fw-bold text-dark mb-2"><i class="bi bi-cpu-fill text-primary me-2"></i>AI 投資組合回溯目標搜尋器</h4>
              <p class="text-muted small">請任意輸入並挑選多檔全球投資目標公司（如：台積電、聯發科、NVDA），系統將深度回溯大數據，精算出同時重疊包含這群目標公司的精選 ETF 陣容。</p>
              
              <div class="row align-items-center g-3" style="position: relative;">
                <div class="col-md-5" style="position: relative;">
                  <label class="form-label fw-bold text-secondary">請輸入個股名稱或代號（支援模糊搜尋與複選）</label>
                  <input type="text" id="matcherInput" class="form-control" placeholder="輸入台股或美股代號/名稱" onkeyup="searchStockSuggestions(this.value, 'matcherSuggestions', 'matcherInput', true)">
                  <div id="matcherSuggestions" class="suggestion-box" style="display: none;"></div>
                </div>
                <div class="col-12 mt-3">
                  <div class="fw-bold text-secondary mb-2">目前已選取的投資目標公司：</div>
                  <div id="selectedTargetContainer" class="d-flex flex-wrap gap-2 p-3 bg-white border rounded" style="min-height: 58px;">
                    <span class="text-muted small py-1" id="noTargetText">尚未選取任何公司，請從上方搜尋框輸入並挑選組合</span>
                  </div>
                </div>
              </div>
            </div>
            
            <div class="card shadow-sm rounded-4 border-0">
              <div class="card-header bg-white py-3 border-bottom"><i class="bi bi-hand-thumbs-up-fill me-2 text-success"></i>大數據重疊包含回溯分析結果</div>
              <div class="table-responsive">
                <table class="table align-middle">
                  <thead>
                    <tr>
                      <th>精選推薦 ETF</th>
                      <th>ETF 名稱</th>
                      <th class="text-center">涵蓋檔數</th>
                      <th class="text-end">所包含您選取目標之總權重(%)</th>
                      <th class="px-4">成分重疊明細對照</th>
                    </tr>
                  </thead>
                  <tbody id="matchResultBody">
                    <tr><td colspan="5" class="text-center py-4 text-muted">請先在上方搜尋並點選加入欲觀測的個股目標組合。</td></tr>
                  </tbody>
                </table>
              </div>
            </div>
          </div>
          
          <!-- 全市場異動總覽 Tab -->
          <div class="custom-tab-content" id="content-c">
            <div class="card p-3 mb-4 bg-light border">
              <div class="row align-items-center g-3">
                <div class="col-md-4">
                  <label class="form-label fw-bold text-dark"><i class="bi bi-calendar-range me-1"></i>全市場異動比較天數 / 範圍</label>
                  <select id="globalRangeType" class="form-select" onchange="toggleGlobalChanges()">
                    <option value="1" selected>昨日比較 (1日變動)</option>
                    <option value="5">週變動比較 (5日變動)</option>
                    <option value="20">月變動比較 (20日區間 / 月線對齊)</option>
                    <option value="custom">自訂指定雙日期區間</option>
                  </select>
                </div>
                <div class="col-md-5" id="globalCustomDateGroup" style="display: none;">
                  <div class="row">
                    <div class="col-6">
                      <label class="form-label small text-muted">基準舊日期 (YYYY-MM-DD)</label>
                      <input type="text" id="globalStartDate" class="form-control" placeholder="如: 2024-01-02">
                    </div>
                    <div class="col-6">
                      <label class="form-label small text-muted">比較新日期 (YYYY-MM-DD)</label>
                      <input type="text" id="globalEndDate" class="form-control" placeholder="如: 2024-01-09">
                    </div>
                  </div>
                </div>
                <div class="col-md-3 pt-md-4">
                  <button class="btn btn-success w-100 mb-2" onclick="loadGlobalChanges()"><i class="bi bi-arrow-repeat me-1"></i>更新異動結果</button>
                  <button class="btn btn-outline-secondary btn-sm w-100" onclick="downloadTableCsv('globalNewBody', 'global_new_changes.csv')">下載新增 CSV</button>
                  <button class="btn btn-outline-secondary btn-sm w-100 mt-1" onclick="downloadTableCsv('globalDelBody', 'global_deleted_changes.csv')">下載剔除 CSV</button>
                </div>
              </div>
              <div id="globalRangeHint" class="small text-muted mt-2"><i class="bi bi-info-circle me-1"></i>目前比較最新兩個交易日，僅統計主動型 ETF 的新增與剔除。</div>
            </div>
            <div class="row g-3 mb-4" id="globalChangeSummary"></div>
            
            <div class="row g-4">
              <div class="col-md-6">
                <div class="card border-0 shadow-sm rounded-4">
                  <div class="card-header bg-white text-danger py-3"><i class="bi bi-plus-circle-fill me-2"></i>全市場 ETF 新增成分股排行</div>
                  <div class="table-responsive" style="max-height: 500px;">
                    <table class="table table-hover align-middle">
                      <thead><tr><th>股票標的</th><th>納入之 ETF 基金清單</th></tr></thead>
                      <tbody id="globalNewBody"></tbody>
                    </table>
                  </div>
                </div>
              </div>
              
              <div class="col-md-6">
                <div class="card border-0 shadow-sm rounded-4">
                  <div class="card-header bg-white text-muted py-3"><i class="bi bi-dash-circle-fill me-2"></i>全市場 ETF 剔除成分股排行</div>
                  <div class="table-responsive" style="max-height: 500px;">
                    <table class="table table-hover align-middle">
                      <thead><tr><th>股票標的</th><th>剔除之 ETF 基金清單</th></tr></thead>
                      <tbody id="globalDelBody"></tbody>
                    </table>
                  </div>
                </div>
              </div>
            </div>
          </div>
          
          <!-- 市場熱度排行 Tab -->
          <div class="custom-tab-content" id="content-d">
            <div class="card p-3 mb-4 bg-light">
              <div class="row align-items-center g-3">
                <div class="col-md-4">
                  <label class="form-label fw-bold text-secondary">熱度統計比較範圍</label>
                  <select id="heatRangeType" class="form-select" onchange="toggleHeatCustomDates()">
                    <option value="1" selected>日變動</option>
                    <option value="5">週變動</option>
                    <option value="20">月變動 (20日區間)</option>
                    <option value="custom">自訂區間</option>
                  </select>
                </div>
                <div class="col-md-5" id="heatCustomDateGroup" style="display: none;">
                  <div class="row">
                    <div class="col-6"><input type="text" id="heatStartDate" class="form-control" placeholder="舊日期 YYYY-MM-DD"></div>
                    <div class="col-6"><input type="text" id="heatEndDate" class="form-control" placeholder="新日期 YYYY-MM-DD"></div>
                  </div>
                </div>
                <div class="col-md-3 pt-md-4">
                  <button class="btn btn-danger w-100 mb-2" onclick="loadMarketHeat()"><i class="bi bi-fire me-1"></i>生成市場熱度分析</button>
                  <button class="btn btn-outline-secondary btn-sm w-100" onclick="downloadTableCsv('heatBuyAmtBodyDom', 'market_heat_buy_amount.csv')">下載買超金額 CSV</button>
                  <button class="btn btn-outline-secondary btn-sm w-100 mt-1" onclick="downloadTableCsv('heatSellAmtBodyDom', 'market_heat_sell_amount.csv')">下載賣超金額 CSV</button>
                </div>
              </div>
            </div>
            <div class="row g-3 mb-4" id="heatSummary"></div>

            <div class="card mb-4 shadow-sm">
              <div class="card-header bg-white text-primary fw-bold d-flex justify-content-between align-items-center">
                <span><i class="bi bi-diagram-3-fill me-2"></i>產業買賣超金額分析</span>
                <span class="small text-muted">依所選區間估算</span>
              </div>
              <div class="row g-0">
                <div class="col-lg-6 border-end">
                  <div class="px-3 pt-3 fw-bold text-danger">產業買超金額 Top 10</div>
                  <div class="table-responsive"><table class="table table-sm table-hover align-middle"><thead><tr><th>排行</th><th>產業</th><th class="text-end">估算金額</th><th class="text-end">淨股數</th></tr></thead><tbody id="heatIndustryBuyBody"></tbody></table></div>
                </div>
                <div class="col-lg-6">
                  <div class="px-3 pt-3 fw-bold text-success">產業賣超金額 Top 10</div>
                  <div class="table-responsive"><table class="table table-sm table-hover align-middle"><thead><tr><th>排行</th><th>產業</th><th class="text-end">估算金額</th><th class="text-end">淨股數</th></tr></thead><tbody id="heatIndustrySellBody"></tbody></table></div>
                </div>
              </div>
            </div>

            <ul class="nav nav-pills mb-4" id="heatTypeTabs" role="tablist">
              <li class="nav-item" role="presentation">
                <button class="nav-link active fw-bold" id="tab-heat-amt" data-bs-toggle="pill" data-bs-target="#heat-amt-pane" type="button" role="tab"><i class="bi bi-currency-dollar me-1"></i>依買賣超金額排行</button>
              </li>
              <li class="nav-item" role="presentation">
                <button class="nav-link fw-bold" id="tab-heat-vol" data-bs-toggle="pill" data-bs-target="#heat-vol-pane" type="button" role="tab"><i class="bi bi-bar-chart-line-fill me-1"></i>依買賣超股數/股數排行</button>
              </li>
            </ul>

            <div class="tab-content" id="heatTabContent">
              <div class="tab-pane fade show active" id="heat-amt-pane" role="tabpanel">
                <h5 class="fw-bold text-primary mb-3"><i class="bi bi-flag-fill me-2"></i>國內標的 (台股) - 買賣超金額排行</h5>
                <div class="row g-4 mb-4">
                  <div class="col-md-6">
                    <div class="card">
                      <div class="card-header text-danger"><i class="bi bi-graph-up-arrow me-2"></i>國內標的 - 買超金額前 10 大</div>
                      <div class="table-responsive">
                        <table class="table align-middle">
                          <thead><tr><th>排行</th><th>股票標的</th><th class="text-end">估算買賣超金額</th><th class="text-end">買賣超股數</th></tr></thead>
                          <tbody id="heatBuyAmtBodyDom"></tbody>
                        </table>
                      </div>
                    </div>
                  </div>
                  <div class="col-md-6">
                    <div class="card">
                      <div class="card-header text-success"><i class="bi bi-graph-down-arrow me-2"></i>國內標的 - 賣超金額前 10 大</div>
                      <div class="table-responsive">
                        <table class="table align-middle">
                          <thead><tr><th>排行</th><th>股票標的</th><th class="text-end">估算買賣超金額</th><th class="text-end">買賣超股數</th></tr></thead>
                          <tbody id="heatSellAmtBodyDom"></tbody>
                        </table>
                      </div>
                    </div>
                  </div>
                </div>

                <h5 class="fw-bold text-primary mb-3"><i class="bi bi-globe me-2"></i>國外標的 - 買賣超金額排行</h5>
                <div class="row g-4">
                  <div class="col-md-6">
                    <div class="card">
                      <div class="card-header text-danger"><i class="bi bi-graph-up-arrow me-2"></i>國外標的 - 買超金額前 10 大</div>
                      <div class="table-responsive">
                        <table class="table align-middle">
                          <thead><tr><th>排行</th><th>股票標的</th><th class="text-end">估算買賣超金額</th><th class="text-end">買賣超股數</th></tr></thead>
                          <tbody id="heatBuyAmtBodyFor"></tbody>
                        </table>
                      </div>
                    </div>
                  </div>
                  <div class="col-md-6">
                    <div class="card">
                      <div class="card-header text-success"><i class="bi bi-graph-down-arrow me-2"></i>國外標的 - 賣超金額前 10 大</div>
                      <div class="table-responsive">
                        <table class="table align-middle">
                          <thead><tr><th>排行</th><th>股票標的</th><th class="text-end">估算買賣超金額</th><th class="text-end">買賣超股數</th></tr></thead>
                          <tbody id="heatSellAmtBodyFor"></tbody>
                        </table>
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              <div class="tab-pane fade" id="heat-vol-pane" role="tabpanel">
                <h5 class="fw-bold text-primary mb-3"><i class="bi bi-flag-fill me-2"></i>國內標的 (台股) - 買賣超股數排行</h5>
                <div class="row g-4 mb-4">
                  <div class="col-md-6">
                    <div class="card">
                      <div class="card-header text-danger"><i class="bi bi-graph-up-arrow me-2"></i>國內標的 - 買超股數前 10 大</div>
                      <div class="table-responsive">
                        <table class="table align-middle">
                          <thead><tr><th>排行</th><th>股票標的</th><th class="text-end">買賣超股數</th><th class="text-end">估算買賣超金額</th></tr></thead>
                          <tbody id="heatBuyVolBodyDom"></tbody>
                        </table>
                      </div>
                    </div>
                  </div>
                  <div class="col-md-6">
                    <div class="card">
                      <div class="card-header text-success"><i class="bi bi-graph-down-arrow me-2"></i>國內標的 - 賣超股數前 10 大</div>
                      <div class="table-responsive">
                        <table class="table align-middle">
                          <thead><tr><th>排行</th><th>股票標的</th><th class="text-end">買賣超股數</th><th class="text-end">估算買賣超金額</th></tr></thead>
                          <tbody id="heatSellVolBodyDom"></tbody>
                        </table>
                      </div>
                    </div>
                  </div>
                </div>

                <h5 class="fw-bold text-primary mb-3"><i class="bi bi-globe me-2"></i>國外標的 - 買賣超股數排行</h5>
                <div class="row g-4">
                  <div class="col-md-6">
                    <div class="card">
                      <div class="card-header text-danger"><i class="bi bi-graph-up-arrow me-2"></i>國外標的 - 買超股數前 10 大</div>
                      <div class="table-responsive">
                        <table class="table align-middle">
                          <thead><tr><th>排行</th><th>股票標的</th><th class="text-end">買賣超股數</th><th class="text-end">估算買賣超金額</th></tr></thead>
                          <tbody id="heatBuyVolBodyFor"></tbody>
                        </table>
                      </div>
                    </div>
                  </div>
                  <div class="col-md-6">
                    <div class="card">
                      <div class="card-header text-success"><i class="bi bi-graph-down-arrow me-2"></i>國外標的 - 賣超股數前 10 大</div>
                      <div class="table-responsive">
                        <table class="table align-middle">
                          <thead><tr><th>排行</th><th>股票標的</th><th class="text-end">買賣超股數</th><th class="text-end">估算買賣超金額</th></tr></thead>
                          <tbody id="heatSellVolBodyFor"></tbody>
                        </table>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
          
          <!-- ETF 交叉比較 Tab -->
          <div class="custom-tab-content" id="content-e">
              <div class="card p-3 mb-4 bg-light">
                <div class="fw-bold text-dark mb-2"><i class="bi bi-check2-square me-1"></i>勾選欲交叉比較的 ETF 基金清單（支援橫向權重與成分相同度分析）</div>
                <div class="d-flex align-items-center gap-2 mb-2">
                  <span class="category-filter-label">比較類別</span>
                  <select id="compareCategoryFilter" class="form-select form-select-sm" style="max-width: 180px;" onchange="filterCompareByCategory()">
                    <option value="all">全部分類</option>
                    <option value="主動型">主動型</option>
                    <option value="高息型">高息型</option>
                    <option value="主題型">主題型</option>
                    <option value="海外型">海外型</option>
                    <option value="市值型">市值型</option>
                    <option value="債券型">債券型</option>
                    <option value="槓桿反向">槓桿反向</option>
                    <option value="期貨型">期貨型</option>
                  </select>
                  <input id="compareEtfSearch" class="form-control form-control-sm" style="max-width: 240px;" placeholder="搜尋比較 ETF" oninput="filterCompareBySearch()">
                  <button class="btn btn-outline-secondary btn-sm" onclick="resetCompareSelection()">重置選取</button>
                </div>
                <div class="d-flex flex-wrap gap-3 p-3 bg-white border rounded" id="compareCheckboxContainer" style="max-height: 240px; overflow-y: auto;"></div>
                <div class="mt-2 text-end">
                  <button class="btn btn-outline-secondary btn-sm" onclick="downloadTableCsv('compareCoreTableBody', 'etf_compare_core.csv')">下載共同核心 CSV</button>
                  <button class="btn btn-outline-secondary btn-sm" onclick="downloadTableCsv('compareUniqueTableBody', 'etf_compare_unique.csv')">下載差異持股 CSV</button>
                  <button class="btn btn-outline-primary btn-sm" onclick="downloadCompareAllCsv()">下載全部持股 CSV</button>
                </div>
            </div>
            <div class="row g-3 mb-4" id="compareSelectionSummary"></div>
            <div class="card mb-4" id="compareSimilarityCard" style="display: none;">
              <div class="card-header bg-white text-primary fw-bold"><i class="bi bi-diagram-3-fill me-2"></i>選定 ETF 成分股相同度分析</div>
              <div class="small text-muted px-3 pt-2">Jaccard 相同度＝共同成分股 ÷ 兩檔 ETF 的不重複成分股；權重重疊以兩檔較小權重加總。實際持有但權重四捨五入為 0.00% 時仍會顯示 0.00%，不會與未持有混淆。</div>
              <div class="table-responsive p-3"><table class="table table-sm table-hover align-middle mb-0"><thead><tr><th>ETF A</th><th>ETF B</th><th class="text-end">共同成分股</th><th class="text-end">相同度</th><th class="text-end">權重重疊</th></tr></thead><tbody id="compareSimilarityBody"></tbody></table></div>
            </div>
            
            <div id="compareSummarySection" style="display: none;" class="mb-4">
              <div class="fw-bold text-secondary mb-2"><i class="bi bi-lightning-charge-fill text-warning me-1"></i>交叉比對核心摘要（Top 3 重疊焦點個股）</div>
              <div class="row g-3" id="compareSummaryCards"></div>
            </div>

            <div class="card mb-4" id="coreHoldingsCard" style="display: none;">
              <div class="card-header bg-white text-primary fw-bold d-flex align-items-center">
                <i class="bi bi-shield-heart-fill me-2 text-danger"></i>【英雄所見略同】共同核心持股矩陣（選定之 ETF 皆全數持有）
              </div>
              <div class="table-responsive" style="max-height: 560px; overflow: auto;">
                <table class="table table-bordered align-middle">
                  <thead><tr id="compareCoreTableHeader"><th>股票代號</th><th>股票名稱</th><th>共同持有度</th></tr></thead>
                  <tbody id="compareCoreTableBody"></tbody>
                </table>
              </div>
            </div>

            <div class="card" id="uniqueHoldingsCard" style="display: none;">
              <div class="card-header bg-white text-secondary fw-bold d-flex align-items-center">
                <i class="bi bi-pie-chart-fill me-2 text-warning"></i>【獨門特色持股】個別差異明細矩陣（僅部分 ETF 持有）
              </div>
              <div class="table-responsive" style="max-height: 560px; overflow: auto;">
                <table class="table table-bordered align-middle">
                  <thead><tr id="compareUniqueTableHeader"><th>股票代號</th><th>股票名稱</th><th>共同持有度</th></tr></thead>
                  <tbody id="compareUniqueTableBody"></tbody>
                </table>
              </div>
            </div>

            <div class="card p-5 text-center text-muted" id="comparePlaceholder">
              <i class="bi bi-grid-3x3-gap mb-3" style="font-size: 3rem;"></i>
              <div>請在上方勾選至少一檔以上的 ETF 基金開始進行多方橫向對照。</div>
            </div>
          </div>

          <div class="custom-tab-content" id="content-i">
            <div class="card p-4 bg-light border-0 mb-4">
              <h4 class="fw-bold text-dark mb-1"><i class="bi bi-clipboard2-check text-warning me-2"></i>資料品質檢查</h4>
              <div class="small text-muted">檢查每檔 ETF 的最新日期、成分股數、權重合計與可比較交易日，快速找出需要補資料的項目。</div>
            </div>
            <div class="row g-3 mb-4" id="qualityKpiCards"></div>
            <div class="card p-3">
              <div class="table-responsive" style="max-height: 650px; overflow: auto;">
                <table class="table table-hover align-middle">
                  <thead><tr><th>ETF</th><th>分類</th><th>最新日期</th><th class="text-end">成分股數</th><th class="text-end">權重合計</th><th>資料狀態</th></tr></thead>
                  <tbody id="qualityTableBody"></tbody>
                </table>
              </div>
            </div>
          </div>

          <div class="custom-tab-content" id="content-k">
            <div class="card p-4 bg-light border-0 mb-4">
              <h4 class="fw-bold text-dark mb-1"><i class="bi bi-trophy-fill text-warning me-2"></i>ETF 含息總報酬與殖利率排名</h4>
              <div class="small text-muted"><b>口徑說明：</b>報酬率採用 Yahoo Finance 還原權息收盤價（<code>adjclose</code>）計算含息總報酬（當日採用證交所即時漲跌幅）；年化報酬率採近 240 個交易日換算 <code>(1+r)^(252/240)-1</code>。殖利率全站統一採<b>近一年實際配息殖利率</b>（<code>近一年累積現金股利 ÷ 最新市價 × 100%</code>）。</div>
            </div>
            <div class="d-flex gap-2 mb-3 flex-wrap">
              <select id="rankingCategoryFilter" class="form-select form-select-sm" style="max-width: 180px;" onchange="renderReturnYieldRanking()"><option value="all">全部分類</option><option value="主動型">主動型</option><option value="高息型">高息型</option><option value="主題型">主題型</option><option value="海外型">海外型</option><option value="市值型">市值型</option><option value="債券型">債券型</option><option value="槓桿反向">槓桿反向</option><option value="期貨型">期貨型</option></select>
              <select id="rankingSortType" class="form-select form-select-sm" style="max-width: 180px;" onchange="renderReturnYieldRanking()"><option value="return">依含息報酬</option><option value="yield">依近一年配息殖利率</option></select>
              <button class="btn btn-outline-secondary btn-sm" onclick="downloadTableCsv('returnRankingBody','etf_return_yield_ranking.csv')">下載排名 CSV</button>
            </div>
            <div class="row g-3 mb-4" id="rankingKpiCards"></div>
            <div class="card p-3">
              <div class="table-responsive" style="max-height: 680px; overflow: auto;">
                <table class="table table-hover align-middle"><thead><tr><th>ETF</th><th>分類</th><th class="text-end">當日</th><th class="text-end">5日(含息)</th><th class="text-end">20日(含息)</th><th class="text-end">60日(含息)</th><th class="text-end">240日(含息)</th><th class="text-end">240日年化(含息)</th><th class="text-end">YTD(含息)</th><th class="text-end" title="近一年累積每股現金股利 ÷ 最新市價 × 100%">近一年配息殖利率</th><th>資料來源與日期</th></tr></thead><tbody id="returnRankingBody"></tbody></table>
              </div>
            </div>
          </div>

          <div class="custom-tab-content" id="content-l">
            <div class="card p-4 bg-light border-0 mb-4">
              <h4 class="fw-bold text-dark mb-1"><i class="bi bi-compass-fill text-success me-2"></i>新手 ETF 快速篩選</h4>
              <div class="small text-muted">先用簡單條件縮小範圍，再回到單檔 ETF、風險集中度與持股異動頁深入確認；這裡是資料篩選工具，不是投資建議。殖利率統一採用<b>近一年實際配息殖利率</b>。</div>
            </div>
            <div class="card p-3 mb-4">
              <div class="row g-3 align-items-end">
                <div class="col-md-3"><label class="form-label small fw-bold">想看的分類</label><select id="beginnerCategory" class="form-select"><option value="all">全部分類</option><option value="主動型">主動型</option><option value="高息型">高息型</option><option value="主題型">主題型</option><option value="海外型">海外型</option><option value="市值型">市值型</option><option value="債券型">債券型</option><option value="槓桿反向">槓桿反向</option><option value="期貨型">期貨型</option></select></div>
                <div class="col-md-3"><label class="form-label small fw-bold">最低近一年配息殖利率</label><select id="beginnerYield" class="form-select"><option value="0">不限</option><option value="2">至少 2%</option><option value="4">至少 4%</option><option value="6">至少 6%</option></select></div>
                <div class="col-md-3"><label class="form-label small fw-bold">前十大權重上限</label><select id="beginnerConcentration" class="form-select"><option value="100">不限</option><option value="60">60% 以下</option><option value="45">45% 以下</option><option value="35">35% 以下</option></select></div>
                <div class="col-md-3"><button class="btn btn-success w-100" onclick="renderBeginnerFinder()"><i class="bi bi-search me-1"></i>開始篩選</button></div>
              </div>
            </div>
            <div class="row g-3 mb-4" id="beginnerKpiCards"></div>
            <div class="card p-3"><div class="table-responsive" style="max-height: 680px; overflow:auto;"><table class="table table-hover align-middle"><thead><tr><th>ETF</th><th>分類</th><th class="text-end">篩選分數</th><th class="text-end" title="近一年累積現金股利 ÷ 最新市價 × 100%">近一年配息殖利率</th><th class="text-end">前十大權重</th><th class="text-end">20日含息報酬</th><th>適合先了解的原因</th></tr></thead><tbody id="beginnerFinderBody"></tbody></table></div></div>
          </div>

          <!-- 即時折溢價監控 Tab -->
          <div class="custom-tab-content" id="content-discount">
            <div class="card p-4 bg-light border-0 mb-4">
              <div class="d-flex justify-content-between align-items-center flex-wrap gap-2">
                <div>
                  <h4 class="fw-bold text-dark mb-1"><i class="bi bi-speedometer2 text-danger me-2"></i>全市場 ETF 即時折溢價監控儀表板</h4>
                  <div class="text-muted small">資料來源：臺灣證券交易所 基本市況報導 (MIS) <span class="nav-source-badge nav-src-official">官方/iNAV</span> | 最後更新：<span id="discountUpdateTime" class="fw-bold text-secondary">無資料</span></div>
                </div>
                <div class="d-flex gap-2">
                  <button class="btn btn-outline-secondary btn-sm" onclick="downloadTableCsv('discountTableBody', 'etf_discount_premium.csv')"><i class="bi bi-download me-1"></i>下載折溢價 CSV</button>
                </div>
              </div>
            </div>

            <!-- KPI Cards -->
            <div class="row g-3 mb-4" id="discountKpiCards"></div>

            <!-- 追高警示榜與撿便宜榜 -->
            <div class="row g-4 mb-4">
              <div class="col-lg-6">
                <div class="card h-100 shadow-sm border-top border-danger border-3">
                  <div class="card-header bg-white text-danger fw-bold d-flex justify-content-between align-items-center">
                    <span><i class="bi bi-fire me-2"></i>🔥 溢價最高 Top 10（追高警示榜）</span>
                    <span class="badge bg-danger-subtle text-danger border border-danger-subtle small">追高買貴風險高</span>
                  </div>
                  <div class="table-responsive">
                    <table class="table table-hover align-middle mb-0">
                      <thead class="table-light"><tr><th>代號</th><th>名稱</th><th class="text-end">市價</th><th class="text-end">預估淨值(來源)</th><th class="text-end">溢價(%)</th><th class="text-center">狀態</th><th>動作</th></tr></thead>
                      <tbody id="topPremiumsBody"></tbody>
                    </table>
                  </div>
                </div>
              </div>
              <div class="col-lg-6">
                <div class="card h-100 shadow-sm border-top border-success border-3">
                  <div class="card-header bg-white text-success fw-bold d-flex justify-content-between align-items-center">
                    <span><i class="bi bi-gem me-2"></i>💎 折價最大 Top 10（撿便宜機會榜）</span>
                    <span class="badge bg-success-subtle text-success border border-success-subtle small">折價安全邊際</span>
                  </div>
                  <div class="table-responsive">
                    <table class="table table-hover align-middle mb-0">
                      <thead class="table-light"><tr><th>代號</th><th>名稱</th><th class="text-end">市價</th><th class="text-end">預估淨值(來源)</th><th class="text-end">折價(%)</th><th class="text-center">狀態</th><th>動作</th></tr></thead>
                      <tbody id="topDiscountsBody"></tbody>
                    </table>
                  </div>
                </div>
              </div>
            </div>

            <!-- 完整折溢價表格 -->
            <div class="card p-3 shadow-sm">
              <div class="d-flex justify-content-between align-items-center flex-wrap gap-2 mb-3">
                <div class="d-flex flex-wrap gap-2 align-items-center">
                  <div class="btn-group btn-group-sm" role="group" id="discountFilterGroup">
                    <button type="button" class="btn btn-outline-primary active" onclick="setDiscountFilter('all', this)">全部</button>
                    <button type="button" class="btn btn-outline-danger" onclick="setDiscountFilter('severe_premium', this)">⚠️ 嚴重溢價</button>
                    <button type="button" class="btn btn-outline-success" onclick="setDiscountFilter('severe_discount', this)">💎 嚴重折價</button>
                    <button type="button" class="btn btn-outline-secondary" onclick="setDiscountFilter('listed', this)">上市</button>
                    <button type="button" class="btn btn-outline-secondary" onclick="setDiscountFilter('otc', this)">上櫃</button>
                  </div>
                  <input type="text" id="discountSearchInput" class="form-control form-control-sm" style="max-width: 220px;" placeholder="搜尋 ETF 代號或名稱" oninput="applyDiscountFilters()">
                  <select id="discountSortSelect" class="form-select form-select-sm" style="max-width: 200px;" onchange="applyDiscountFilters()">
                    <option value="ratio_desc">折溢價率：高 → 低</option>
                    <option value="ratio_asc">折溢價率：低 → 高</option>
                    <option value="price_desc">市價：高 → 低</option>
                    <option value="nav_desc">預估淨值：高 → 低</option>
                  </select>
                </div>
                <div class="small text-muted" id="discountTableCount">共 - 檔</div>
              </div>
              <div class="table-responsive" style="max-height: 680px; overflow: auto;">
                <table class="table table-hover align-middle">
                  <thead class="table-light sticky-top">
                    <tr>
                      <th>代號</th>
                      <th>名稱</th>
                      <th>市場</th>
                      <th class="text-end">成交市價</th>
                      <th class="text-end">預估淨值 (來源)</th>
                      <th class="text-end">折溢價額</th>
                      <th class="text-end">折溢價率(%)</th>
                      <th class="text-center">狀態</th>
                      <th class="text-end">前日淨值</th>
                      <th>報價時間</th>
                      <th class="text-center">操作</th>
                    </tr>
                  </thead>
                  <tbody id="discountTableBody"></tbody>
                </table>
              </div>
            </div>
          </div>

          <!-- ETF 除權息與配息行事曆 Tab -->
          <div class="custom-tab-content" id="content-dividend">
            <div class="card p-4 bg-light border-0 mb-4">
              <div class="d-flex justify-content-between align-items-center flex-wrap gap-2">
                <div>
                  <h4 class="fw-bold text-dark mb-1"><i class="bi bi-calendar-check text-warning me-2"></i>ETF 除權息與配息行事曆</h4>
                  <div class="text-muted small">資料來源：臺灣證券交易所 (TWSE TWT48U 除權除息預告表) | 最後更新：<span id="dividendUpdateTime" class="fw-bold text-secondary">-</span></div>
                </div>
                <div class="d-flex gap-2">
                  <button class="btn btn-outline-secondary btn-sm" onclick="downloadTableCsv('dividendTableBody', 'etf_dividend_calendar.csv')"><i class="bi bi-download me-1"></i>下載行事曆 CSV</button>
                </div>
              </div>
            </div>

            <!-- KPI Cards -->
            <div class="row g-3 mb-4" id="dividendKpiCards"></div>

            <!-- 近期重點除息卡片 (Timeline View) -->
            <div class="card p-3 mb-4 shadow-sm">
              <div class="fw-bold text-dark mb-3"><i class="bi bi-clock-history text-warning me-2"></i>近期即將除息標的速覽</div>
              <div class="row g-3" id="dividendTimelineCards"></div>
            </div>

            <!-- 完整除權息表格 -->
            <div class="card p-3 shadow-sm">
              <div class="d-flex justify-content-between align-items-center flex-wrap gap-2 mb-3">
                <div class="d-flex flex-wrap gap-2 align-items-center">
                  <div class="btn-group btn-group-sm" role="group" id="dividendFilterGroup">
                    <button type="button" class="btn btn-outline-primary active" onclick="setDividendFilter('all', this)">全部標的</button>
                    <button type="button" class="btn btn-outline-secondary" onclick="setDividendFilter('etf', this)">僅 ETF</button>
                    <button type="button" class="btn btn-outline-secondary" onclick="setDividendFilter('stock', this)">僅個股</button>
                  </div>
                  <input type="text" id="dividendSearchInput" class="form-control form-control-sm" style="max-width: 220px;" placeholder="搜尋代號或名稱" oninput="applyDividendFilters()">
                  <select id="dividendSortSelect" class="form-select form-select-sm" style="max-width: 180px;" onchange="applyDividendFilters()">
                    <option value="date_asc">除息日：近 → 遠</option>
                    <option value="date_desc">除息日：遠 → 近</option>
                    <option value="cash_desc">每股配息：高 → 低</option>
                  </select>
                </div>
                <div class="small text-muted" id="dividendTableCount">共 - 筆除息日程</div>
              </div>
              <div class="table-responsive" style="max-height: 680px; overflow: auto;">
                <table class="table table-hover align-middle">
                  <thead class="table-light sticky-top">
                    <tr>
                      <th>除息日期</th>
                      <th>除息前最後買進日</th>
                      <th>證券代號</th>
                      <th>證券名稱</th>
                      <th>類別</th>
                      <th>除權息型態</th>
                      <th class="text-end">每股現金股利 (元)</th>
                      <th class="text-end">除息參考價</th>
                      <th class="text-center">操作</th>
                    </tr>
                  </thead>
                  <tbody id="dividendTableBody"></tbody>
                </table>
              </div>
            </div>
          </div>

          <!-- 三大法人買賣超日報 Tab -->
          <div class="custom-tab-content" id="content-institutional">
            <div class="card p-4 bg-light border-0 mb-4">
              <div class="d-flex justify-content-between align-items-center flex-wrap gap-2">
                <div>
                  <h4 class="fw-bold text-dark mb-1"><i class="bi bi-bank text-info me-2"></i>三大法人買賣超日報與排行分析</h4>
                  <div class="text-muted small">資料來源：臺灣證券交易所 (TWSE T86) | 交易日期：<span id="instTradeDate" class="fw-bold text-secondary">-</span></div>
                </div>
                <div class="d-flex gap-2">
                  <button class="btn btn-outline-secondary btn-sm" onclick="downloadTableCsv('instTableBody', 'institutional_investors.csv')"><i class="bi bi-download me-1"></i>下載買賣超 CSV</button>
                </div>
              </div>
            </div>

            <!-- KPI Cards -->
            <div class="row g-3 mb-4" id="instKpiCards"></div>

            <div class="d-flex justify-content-end align-items-center gap-2 mb-3">
              <span class="small text-muted">下方排行顯示：</span>
              <div class="btn-group btn-group-sm" role="group" id="instMetricGroup">
                <button type="button" class="btn btn-primary active" onclick="setInstMetric('amount', this)">買賣超金額</button>
                <button type="button" class="btn btn-outline-primary" onclick="setInstMetric('lots', this)">買賣超張數</button>
              </div>
            </div>

            <!-- 三大排行榜：固定外資 → 投信 → 三大法人，並同時提供買超與賣超 -->
            <div class="row g-4 mb-4">
              <div class="col-xl-4"><div class="card shadow-sm border-top border-danger border-3">
                <div class="card-header bg-white text-danger fw-bold"><i class="bi bi-globe2 me-2"></i>外資及陸資</div>
                <div class="row g-0"><div class="col-md-6 border-end"><div class="small fw-bold text-danger px-3 pt-2">買超 Top 10</div><div class="table-responsive"><table class="table table-sm table-hover align-middle mb-0"><thead class="table-light"><tr><th>代號/名稱</th><th class="text-end" id="topForeignMetricHead">金額</th><th>動作</th></tr></thead><tbody id="topForeignBuyBody"></tbody></table></div></div><div class="col-md-6"><div class="small fw-bold text-success px-3 pt-2">賣超 Top 10</div><div class="table-responsive"><table class="table table-sm table-hover align-middle mb-0"><thead class="table-light"><tr><th>代號/名稱</th><th class="text-end">金額</th><th>動作</th></tr></thead><tbody id="topForeignSellBody"></tbody></table></div></div></div>
              </div></div>
              <div class="col-xl-4"><div class="card shadow-sm border-top border-primary border-3">
                <div class="card-header bg-white text-primary fw-bold"><i class="bi bi-building me-2"></i>投信</div>
                <div class="row g-0"><div class="col-md-6 border-end"><div class="small fw-bold text-danger px-3 pt-2">買超 Top 10</div><div class="table-responsive"><table class="table table-sm table-hover align-middle mb-0"><thead class="table-light"><tr><th>代號/名稱</th><th class="text-end" id="topTrustMetricHead">金額</th><th>動作</th></tr></thead><tbody id="topTrustBuyBody"></tbody></table></div></div><div class="col-md-6"><div class="small fw-bold text-success px-3 pt-2">賣超 Top 10</div><div class="table-responsive"><table class="table table-sm table-hover align-middle mb-0"><thead class="table-light"><tr><th>代號/名稱</th><th class="text-end">金額</th><th>動作</th></tr></thead><tbody id="topTrustSellBody"></tbody></table></div></div></div>
              </div></div>
              <div class="col-xl-4"><div class="card shadow-sm border-top border-warning border-3">
                <div class="card-header bg-white text-dark fw-bold"><i class="bi bi-stars me-2"></i>三大法人合計</div>
                <div class="row g-0"><div class="col-md-6 border-end"><div class="small fw-bold text-danger px-3 pt-2">買超 Top 10</div><div class="table-responsive"><table class="table table-sm table-hover align-middle mb-0"><thead class="table-light"><tr><th>代號/名稱</th><th class="text-end" id="topTotalMetricHead">金額</th><th>動作</th></tr></thead><tbody id="topTotalBuyBody"></tbody></table></div></div><div class="col-md-6"><div class="small fw-bold text-success px-3 pt-2">賣超 Top 10</div><div class="table-responsive"><table class="table table-sm table-hover align-middle mb-0"><thead class="table-light"><tr><th>代號/名稱</th><th class="text-end">金額</th><th>動作</th></tr></thead><tbody id="topTotalSellBody"></tbody></table></div></div></div>
              </div></div>
            </div>

            <!-- 完整買賣超明細表格 -->
            <div class="card p-3 shadow-sm">
              <div class="d-flex justify-content-between align-items-center flex-wrap gap-2 mb-3">
                <div class="d-flex flex-wrap gap-2 align-items-center">
                  <div class="btn-group btn-group-sm" role="group" id="instFilterGroup">
                    <button type="button" class="btn btn-outline-primary active" onclick="setInstFilter('all', this)">全部標的</button>
                    <button type="button" class="btn btn-outline-secondary" onclick="setInstFilter('etf', this)">僅 ETF</button>
                    <button type="button" class="btn btn-outline-secondary" onclick="setInstFilter('stock', this)">僅個股</button>
                  </div>
                  <input type="text" id="instSearchInput" class="form-control form-control-sm" style="max-width: 220px;" placeholder="搜尋代號或名稱" oninput="applyInstFilters()">
                  <select id="instSortSelect" class="form-select form-select-sm" style="max-width: 200px;" onchange="applyInstFilters()">
                    <option value="total_desc">三大法人合計買超：高 → 低</option>
                    <option value="total_asc">三大法人合計賣超：多 → 少</option>
                    <option value="trust_desc">投信買超：高 → 低</option>
                    <option value="foreign_desc">外資買超：高 → 低</option>
                    <option value="dealer_desc">自營商買超：高 → 低</option>
                  </select>
                </div>
                <div class="small text-muted" id="instTableCount">共 - 檔標的</div>
              </div>
              <div class="table-responsive" style="max-height: 680px; overflow: auto;">
                <table class="table table-hover align-middle">
                  <thead class="table-light sticky-top">
                    <tr>
                      <th>證券代號</th>
                      <th>證券名稱</th>
                      <th>標的類型</th>
                      <th class="text-end" id="instForeignHead">外資及陸資 (張)</th>
                      <th class="text-end" id="instTrustHead">投信買賣超 (張)</th>
                      <th class="text-end" id="instDealerHead">自營商買賣超 (張)</th>
                      <th class="text-end" id="instTotalHead">三大法人合計 (張)</th>
                      <th class="text-center">操作</th>
                    </tr>
                  </thead>
                  <tbody id="instTableBody"></tbody>
                </table>
              </div>
            </div>
          </div>

          <!-- 產業法人買賣超 Tab -->
          <div class="custom-tab-content" id="content-industry">
            <div class="card p-4 bg-light border-0 mb-4">
              <div class="d-flex justify-content-between align-items-center flex-wrap gap-2">
                <div>
                  <h4 class="fw-bold text-dark mb-1"><i class="bi bi-bar-chart-steps text-warning me-2"></i>產業法人買賣超金額分析</h4>
                  <div class="text-muted small">只統計個股；產業名稱以「代號」工作表 C 欄為準。若 C 欄內容是數字代碼，頁面會原樣顯示該代碼（例如 91），不會自行猜測名稱。</div>
                </div>
                <span class="badge bg-white text-secondary border" id="industryInstDate">-</span>
              </div>
            </div>
            <div class="row g-3 mb-4" id="industryKpiCards"></div>
            <div class="card p-3 shadow-sm">
              <div class="d-flex justify-content-between align-items-center flex-wrap gap-2 mb-3">
                <span class="fw-bold text-secondary">產業買賣超金額分析</span>
                <input type="text" id="industrySearchInput" class="form-control form-control-sm" style="max-width:220px" placeholder="搜尋產業" oninput="applyIndustryFilter()">
              </div>
              <div class="row g-4">
                <div class="col-lg-6">
                  <div class="fw-bold text-danger mb-2">產業買超金額 Top 10</div>
                  <div class="table-responsive">
                    <table class="table table-hover align-middle">
                      <thead class="table-light"><tr><th>排名</th><th>產業</th><th class="text-end">估算金額</th><th class="text-end">淨股數</th></tr></thead>
                      <tbody id="industryBuyTopBody"></tbody>
                    </table>
                  </div>
                </div>
                <div class="col-lg-6">
                  <div class="fw-bold text-success mb-2">產業賣超金額 Top 10</div>
                  <div class="table-responsive">
                    <table class="table table-hover align-middle">
                      <thead class="table-light"><tr><th>排名</th><th>產業</th><th class="text-end">估算金額</th><th class="text-end">淨股數</th></tr></thead>
                      <tbody id="industrySellTopBody"></tbody>
                    </table>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- 發行單位數與資金流向 Tab -->
          <div class="custom-tab-content" id="content-flow">
            <div class="card p-4 bg-light border-0 mb-4">
              <div class="d-flex justify-content-between align-items-center flex-wrap gap-2">
                <div>
                  <h4 class="fw-bold text-dark mb-1"><i class="bi bi-cash-stack text-success me-2"></i>ETF 發行單位數與資金流向追蹤</h4>
                  <div class="text-muted small">資料來源：臺灣證券交易所 MIS | 資料日期：<span id="flowTradeDate" class="fw-bold text-secondary">-</span> | 最後更新：<span id="flowUpdateTime" class="fw-bold text-secondary">-</span></div>
                </div>
                <div class="d-flex gap-2">
                  <button class="btn btn-outline-secondary btn-sm" onclick="downloadTableCsv('flowTableBody', 'etf_shares_flow.csv')"><i class="bi bi-download me-1"></i>下載資金流向 CSV</button>
                </div>
              </div>
            </div>

            <!-- KPI Cards -->
            <div class="row g-3 mb-4" id="flowKpiCards"></div>

            <!-- 三大流向榜單 (巨無霸規模、單日吸金王、資金撤退榜) -->
            <div class="row g-4 mb-4">
                <div class="col-lg-4 order-lg-2">
                <div class="card h-100 shadow-sm border-top border-primary border-3">
                  <div class="card-header bg-white text-primary fw-bold d-flex justify-content-between align-items-center">
                    <span><i class="bi bi-trophy-fill me-2"></i>👑 ETF 資產規模巨無霸 Top 10</span>
                    <span class="badge bg-primary-subtle text-primary border small">AUM 最大</span>
                  </div>
                  <div class="table-responsive">
                    <table class="table table-sm table-hover align-middle mb-0">
                      <thead class="table-light"><tr><th>代號/名稱</th><th class="text-end">規模(億)</th><th class="text-end">發行張數</th><th>動作</th></tr></thead>
                      <tbody id="topScaleBody"></tbody>
                    </table>
                  </div>
                </div>
              </div>
                <div class="col-lg-4 order-lg-1">
                <div class="card h-100 shadow-sm border-top border-danger border-3">
                  <div class="card-header bg-white text-danger fw-bold d-flex justify-content-between align-items-center">
                    <span><i class="bi bi-arrow-down-circle-fill me-2"></i>💰 單日吸金王 Top 10 (淨流入)</span>
                    <span class="badge bg-danger-subtle text-danger border small">資金大舉湧入</span>
                  </div>
                  <div class="table-responsive">
                    <table class="table table-sm table-hover align-middle mb-0">
                      <thead class="table-light"><tr><th>代號/名稱</th><th class="text-end">淨流入(億)</th><th class="text-end">申購張數</th><th>動作</th></tr></thead>
                      <tbody id="topInflowBody"></tbody>
                    </table>
                  </div>
                </div>
              </div>
                <div class="col-lg-4 order-lg-3">
                <div class="card h-100 shadow-sm border-top border-success border-3">
                  <div class="card-header bg-white text-success fw-bold d-flex justify-content-between align-items-center">
                    <span><i class="bi bi-arrow-up-circle-fill me-2"></i>🏃 單日資金撤退榜 Top 10 (淨流出)</span>
                    <span class="badge bg-success-subtle text-success border small">資金贖回減碼</span>
                  </div>
                  <div class="table-responsive">
                    <table class="table table-sm table-hover align-middle mb-0">
                      <thead class="table-light"><tr><th>代號/名稱</th><th class="text-end">淨流出(億)</th><th class="text-end">贖回張數</th><th>動作</th></tr></thead>
                      <tbody id="topOutflowBody"></tbody>
                    </table>
                  </div>
                </div>
              </div>
            </div>

            <!-- 完整發行單位數與資金流向表格 -->
            <div class="card p-3 shadow-sm">
              <div class="d-flex justify-content-between align-items-center flex-wrap gap-2 mb-3">
                <div class="d-flex flex-wrap gap-2 align-items-center">
                  <input type="text" id="flowSearchInput" class="form-control form-control-sm" style="max-width: 220px;" placeholder="搜尋 ETF 代號或名稱" oninput="applyFlowFilters()">
                  <select id="flowSortSelect" class="form-select form-select-sm" style="max-width: 200px;" onchange="applyFlowFilters()">
                    <option value="aum_desc">資產規模 (AUM)：大 → 小</option>
                    <option value="inflow_desc">資金淨流入：多 → 少</option>
                    <option value="outflow_desc">資金淨流出：多 → 少</option>
                    <option value="units_desc">發行張數：多 → 少</option>
                    <option value="change_desc">申贖變動張數：多 → 少</option>
                  </select>
                </div>
                <div class="small text-muted" id="flowTableCount">共 - 檔 ETF</div>
              </div>
              <div class="table-responsive" style="max-height: 680px; overflow: auto;">
                <table class="table table-hover align-middle">
                  <thead class="table-light sticky-top">
                    <tr>
                      <th>ETF代號</th>
                      <th>ETF名稱</th>
                      <th class="text-end">成交市價</th>
                      <th class="text-end">預估淨值</th>
                      <th class="text-end">總發行張數 (張)</th>
                      <th class="text-end">申贖變動 (張)</th>
                      <th class="text-end">資產規模 (億元)</th>
                      <th class="text-end">估計單日淨流向 (億元)</th>
                      <th>資料時間</th>
                      <th class="text-center">操作</th>
                    </tr>
                  </thead>
                  <tbody id="flowTableBody"></tbody>
                </table>
              </div>
            </div>
          </div>

        </div>
      </div>

      <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js"></script>
      <script>
        const globalRawData = __DATA_PLACEHOLDER__;
        const twseLiveMarketData = __TWSE_PLACEHOLDER__;
        const tickerMappingData = __TICKER_PLACEHOLDER__;
        const etfNameMappingData = __ETF_NAME_PLACEHOLDER__;
        const etfCategoryData = __ETF_CATEGORY_PLACEHOLDER__;
        const priceHistoryData = __PRICE_HISTORY_PLACEHOLDER__;
        const geminiInsight = __GEMINI_PLACEHOLDER__;
        const geminiByEtf = __GEMINI_BY_ETF_PLACEHOLDER__;
        const etfTtmDivData = __ETF_TTM_DIV_PLACEHOLDER__;
        const discountPremiumRaw = __DISCOUNT_PLACEHOLDER__;
        const dividendCalendarRaw = __DIVIDEND_PLACEHOLDER__;
        const institutionalRaw = __INSTITUTIONAL_PLACEHOLDER__;
        const sharesFlowRaw = __SHARES_FLOW_PLACEHOLDER__;
        const appUpdatedAt = __APP_UPDATED_AT_PLACEHOLDER__;

        const discountMap = {};
        if (discountPremiumRaw && Array.isArray(discountPremiumRaw.data)) {
            discountPremiumRaw.data.forEach(item => { if (item.code) discountMap[item.code] = item; });
        }
        const dividendMap = {};
        if (dividendCalendarRaw && Array.isArray(dividendCalendarRaw.events)) {
            dividendCalendarRaw.events.forEach(item => { if (item.code) dividendMap[item.code] = item; });
        }
        const institutionalMap = {};
        if (institutionalRaw && Array.isArray(institutionalRaw.data)) {
            institutionalRaw.data.forEach(item => { if (item.code) institutionalMap[item.code] = item; });
        }
        const sharesFlowMap = {};
        if (sharesFlowRaw && Array.isArray(sharesFlowRaw.data)) {
            sharesFlowRaw.data.forEach(item => { if (item.code) sharesFlowMap[item.code] = item; });
        }

        // 可在此指定首頁、ETF清單、比較與雷達的顯示順序。
        // 未列出的 ETF 會依代號自然排序接在後面。
        const ETF_DISPLAY_ORDER = [
            "0050", "0051", "0052", "0053", "0056", "006208", "00878", "00919"
        ];
        const ETF_ORDER_INDEX = new Map(ETF_DISPLAY_ORDER.map((code, index) => [code, index]));
        const CATEGORY_ORDER = ["主動型", "高息型", "主題型", "海外型", "市值型", "債券型", "槓桿反向", "期貨型"];

        function getEtfCategory(code) {
            if (etfCategoryData[code]) return etfCategoryData[code];
            const upper = String(code || '').trim().toUpperCase();
            if (/^00\\d+B$/.test(upper)) return "債券型";
            if (/^00\\d+[LR]$/.test(upper)) return "槓桿反向";
            if (/^00\\d+U$/.test(upper)) return "期貨型";
            if (/^00\\d+A$/.test(upper)) return "主動型";
            return "未分類";
        }

        function getEtfName(code) {
            const mapped = etfNameMappingData[code];
            const liveName = twseLiveMarketData[code] && twseLiveMarketData[code].name;
            return mapped || liveName || `ETF ${code}`;
        }

        function getSecurityIdentityKey(code) {
            let text = String(code || '').trim().toUpperCase().replace(/[._-]+/g, ' ').replace(/\\s+/g, ' ').trim();
            text = text.replace(/\\s+(US|UQ|UW|UN|UP|UD|UR|UF)$/, '');
            if (/^[A-Z]+US$/.test(text)) text = text.slice(0, -2);
            return text || String(code || '').trim().toUpperCase();
        }

        function getRowSecurityKey(row) {
            return row?.security_key || getSecurityIdentityKey(row?.stock);
        }

        function categoryClass(category) {
            const classes = {
                "主動型": "category-active",
                "高息型": "category-dividend",
                "主題型": "category-theme",
                "海外型": "category-overseas",
                "市值型": "category-market",
                "債券型": "category-bond",
                "槓桿反向": "category-leveraged",
                "期貨型": "category-futures"
            };
            return classes[category] || "category-unknown";
        }

        function categoryBadgeHtml(category) {
            return `<span class="category-badge ${categoryClass(category)}">${category}</span>`;
        }

        function isActiveEtf(code) {
            return getEtfCategory(code) === "主動型";
        }

        function toNumber(value) {
            if (value === null || value === undefined || value === "") return 0;
            if (typeof value === "number") return Number.isFinite(value) ? value : 0;
            const text = String(value).trim().replace(/['’＇,]/g, '').replace(/%/g, '');
            if (!text || text === '-' || text === '--' || text.toLowerCase() === 'nan') return 0;
            const number = Number(text);
            return Number.isFinite(number) ? number : 0;
        }

        function sortEtfCodes(codes) {
            return [...new Set(codes.filter(Boolean))].sort((a, b) => {
                const ac = CATEGORY_ORDER.indexOf(getEtfCategory(a));
                const bc = CATEGORY_ORDER.indexOf(getEtfCategory(b));
                if (ac !== bc) return (ac < 0 ? 999 : ac) - (bc < 0 ? 999 : bc);
                const ai = ETF_ORDER_INDEX.has(a) ? ETF_ORDER_INDEX.get(a) : Number.MAX_SAFE_INTEGER;
                const bi = ETF_ORDER_INDEX.has(b) ? ETF_ORDER_INDEX.get(b) : Number.MAX_SAFE_INTEGER;
                if (ai !== bi) return ai - bi;
                return String(a).localeCompare(String(b), 'en', { numeric: true });
            });
        }

        function getLiveQuote(code) {
            let quote = twseLiveMarketData[code];
            if (!quote) {
                const normalized = String(code).replace(/^0+/, '') || '0';
                const matchedKey = Object.keys(twseLiveMarketData).find(key => {
                    return (String(key).replace(/^0+/, '') || '0') === normalized;
                });
                quote = matchedKey ? twseLiveMarketData[matchedKey] : null;
            }
            if (!quote) return { price: 0, changePct: null, volume: 0, nav: 0 };

            const lastPrice = toNumber(quote.z);
            const yesterday = toNumber(quote.y);
            const price = lastPrice || toNumber(quote.price) || yesterday;
            let changePct = quote.change_pct;
            if (changePct === null || changePct === undefined || changePct === '') {
                const comparisonPrice = lastPrice || toNumber(quote.price) || yesterday;
                changePct = comparisonPrice > 0 && yesterday > 0
                    ? ((comparisonPrice - yesterday) / yesterday) * 100
                    : null;
            } else {
                changePct = toNumber(changePct);
            }
            return {
                price: price,
                changePct: changePct,
                volume: toNumber(quote.v),
                nav: toNumber(quote.nav || quote.est_nav || quote.i || quote.it || quote.ip)
            };
        }

        function getEstimatedNav(etfCode) {
            const disc = discountMap[etfCode];
            if (disc && toNumber(disc.nav) > 0) {
                return {
                    value: toNumber(disc.nav),
                    source: `證交所 MIS 即時預估淨值${disc.time ? ` (${disc.time})` : ''}`,
                    badgeText: '官方/iNAV',
                    badgeClass: 'nav-src-official'
                };
            }
            const quote = getLiveQuote(etfCode);
            if (quote.nav > 0) {
                return {
                    value: quote.nav,
                    source: '證交所 MIS 即時估計淨值',
                    badgeText: '官方/iNAV',
                    badgeClass: 'nav-src-official'
                };
            }

            // 證交所未回傳估計淨值時，以持股總市值除以流通在外單位數估算：
            // NAV_est = (Σ(持有股數_i × 成分股價格_i) ÷ (涵蓋權重% / 100)) ÷ 流通在外單位數
            const flow = sharesFlowMap[etfCode];
            const outstandingUnits = flow
                ? (toNumber(flow.total_units) || toNumber(flow.units) || (toNumber(flow.total_lots) * 1000))
                : 0;
            if (outstandingUnits > 0) {
                const snapshot = latestEtfSnapshot(etfCode).rows;
                let portfolioValue = 0;
                let coveredWeight = 0;
                snapshot.forEach(row => {
                    if (!isNormalStock(row.stock, row.name)) return;
                    const vol = toNumber(row.volume);
                    const w = toNumber(row.weight);
                    let px = toNumber(row.price);
                    if (px <= 0 && priceHistoryData[row.stock]) {
                        const histDates = Object.keys(priceHistoryData[row.stock]).sort();
                        if (histDates.length) px = toNumber(priceHistoryData[row.stock][histDates[histDates.length - 1]]);
                    }
                    if (vol > 0 && px > 0 && w > 0) {
                        portfolioValue += vol * px;
                        coveredWeight += w;
                    }
                });
                if (portfolioValue > 0 && coveredWeight > 0) {
                    const scaledAum = portfolioValue / (coveredWeight / 100);
                    const navEst = scaledAum / outstandingUnits;
                    if (navEst > 0) {
                        return {
                            value: navEst,
                            source: `持股估算 ÷ 流通在外單位 (${outstandingUnits.toLocaleString()} 單位)｜涵蓋權重 ${coveredWeight.toFixed(2)}%`,
                            badgeText: '持股估算',
                            badgeClass: 'nav-src-est'
                        };
                    }
                }
            }
            return quote.price > 0
                ? { value: quote.price, source: '無淨值或流通單位資料，以市價暫代', badgeText: '市價代理', badgeClass: 'nav-src-proxy' }
                : { value: 0, source: '無資料', badgeText: '無資料', badgeClass: 'nav-src-proxy' };
        }

        let selectedEtf = null;
        let selectedTargetStocks = [];
        let currentEtfStocks = [];       
        let selectedIndustries = [];     
        let industryChartInstance = null; 
        let stockCategoryChartInstance = null;
        let etfHoldingChangeChartInstance = null;

        const TAB_TO_GROUP = {
            'tab-home': 'overview', 'tab-l': 'overview', 'tab-f': 'overview',
            'tab-a': 'single', 'tab-b': 'single', 'tab-e': 'single',
            'tab-c': 'market', 'tab-d': 'market', 'tab-k': 'market',
            'tab-discount': 'trading', 'tab-dividend': 'trading', 'tab-institutional': 'trading', 'tab-industry': 'trading', 'tab-flow': 'trading'
        };

        function selectNavGroup(groupName) {
            document.querySelectorAll('#navGroupBar .nav-group-btn').forEach(btn => {
                btn.classList.toggle('active', btn.dataset.group === groupName);
            });
            let firstVisibleTab = null;
            let hasActiveInGroup = false;
            document.querySelectorAll('#mainTabs .nav-item').forEach(li => {
                const inGroup = li.dataset.group === groupName;
                li.classList.toggle('group-hidden', !inGroup);
                if (inGroup) {
                    const btn = li.querySelector('.nav-link');
                    if (btn && !firstVisibleTab) firstVisibleTab = btn;
                    if (btn && btn.classList.contains('active')) hasActiveInGroup = true;
                }
            });
            if (!hasActiveInGroup && firstVisibleTab) {
                firstVisibleTab.click();
            }
        }

        function syncUrlHash(contentId, tabId) {
            const hashStr = `#tab=${encodeURIComponent(contentId)}&btn=${encodeURIComponent(tabId || '')}`;
            try {
                if (window.location.hash !== hashStr) {
                    history.replaceState(null, '', hashStr);
                }
            } catch (e) {}
            try {
                if (window.parent && window.parent !== window && window.parent.location.hash !== hashStr) {
                    window.parent.history.replaceState(null, '', hashStr);
                }
            } catch (e) {
                // 跨網域 sandbox 時自動退回僅保留 iframe hash
            }
        }

        function restoreTabFromHash() {
            let rawHash = '';
            try {
                if (window.parent && window.parent !== window && window.parent.location.hash) {
                    rawHash = window.parent.location.hash;
                }
            } catch (e) {}
            if (!rawHash) rawHash = window.location.hash || '';
            if (!rawHash.startsWith('#')) return false;
            const params = new URLSearchParams(rawHash.slice(1));
            const contentId = params.get('tab');
            const tabId = params.get('btn');
            if (contentId && document.getElementById(contentId)) {
                switchTab(contentId, tabId || '', false);
                return true;
            }
            return false;
        }

        window.addEventListener('hashchange', restoreTabFromHash);

        window.onload = function() {
            document.getElementById('loading').style.display = 'none';
            if (!globalRawData || globalRawData.length === 0) {
                const warning = document.getElementById('historyDataWarning');
                if (warning) warning.style.display = 'block';
            }
            initDashboard();
            if (!restoreTabFromHash()) {
                selectNavGroup('overview');
            }
        };

        function switchTab(contentId, tabId, shouldSyncHash = true) {
            document.querySelectorAll('.custom-tab-content').forEach(el => el.classList.remove('active'));
            document.querySelectorAll('#mainTabs .nav-link').forEach(el => el.classList.remove('active'));
            const targetContent = document.getElementById(contentId);
            if (targetContent) targetContent.classList.add('active');
            const tab = tabId ? document.getElementById(tabId) : null;
            if (tab) {
                tab.classList.add('active');
                const groupName = TAB_TO_GROUP[tabId];
                if (groupName) {
                    document.querySelectorAll('#navGroupBar .nav-group-btn').forEach(btn => {
                        btn.classList.toggle('active', btn.dataset.group === groupName);
                    });
                    document.querySelectorAll('#mainTabs .nav-item').forEach(li => {
                        li.classList.toggle('group-hidden', li.dataset.group !== groupName);
                    });
                }
            }
            document.querySelectorAll('.navbar-tool-btn').forEach(el => el.classList.remove('active'));
            if (tab && tab.classList.contains('navbar-tool-btn')) tab.classList.add('active');

            if (shouldSyncHash) syncUrlHash(contentId, tabId);

            if (contentId === 'content-g') {
                renderRiskAnalysis();
            } else if (contentId === 'content-i') {
                renderQualityAnalysis();
            } else if (contentId === 'content-c') {
                loadGlobalChanges();
            } else if (contentId === 'content-d') {
                loadMarketHeat();
            } else if (contentId === 'content-k') {
                renderReturnYieldRanking();
            } else if (contentId === 'content-l') {
                renderBeginnerFinder();
            } else if (contentId === 'content-discount') {
                renderDiscountPremiumView();
            } else if (contentId === 'content-dividend') {
                renderDividendCalendarView();
            } else if (contentId === 'content-institutional') {
                renderInstitutionalView();
            } else if (contentId === 'content-industry') {
                renderIndustryInstitutionalView();
            } else if (contentId === 'content-flow') {
                renderSharesFlowView();
            }
        }

        function latestEtfSnapshot(etfCode) {
            const rows = globalRawData.filter(row => row.etf === etfCode);
            const dates = [...new Set(rows.map(row => row.date))].sort((a, b) => new Date(a) - new Date(b));
            const latestDate = dates[dates.length - 1];
            return {rows: rows.filter(row => row.date === latestDate && isNormalStock(row.stock, row.name)), dates, latestDate};
        }

        function renderRiskAnalysis() {
            const selected = document.getElementById('riskCategoryFilter')?.value || 'all';
            const etfs = sortEtfCodes([...new Set(globalRawData.map(row => row.etf))])
                .filter(code => selected === 'all' || getEtfCategory(code) === selected);
            const stats = etfs.map(code => {
                const snapshot = latestEtfSnapshot(code);
                const weights = snapshot.rows.map(row => toNumber(row.weight)).sort((a, b) => b - a);
                const top10 = weights.slice(0, 10).reduce((sum, value) => sum + value, 0);
                const hhi = weights.reduce((sum, value) => sum + Math.pow(value / 100, 2), 0);
                const risk = top10 >= 50 ? '集中度高' : (top10 >= 35 ? '中度集中' : '相對分散');
                const previousDate = snapshot.dates.length > 1 ? snapshot.dates[snapshot.dates.length - 2] : null;
                const allRows = globalRawData.filter(row => row.etf === code);
                const previousRows = previousDate ? allRows.filter(row => row.date === previousDate && isNormalStock(row.stock, row.name)) : [];
                const volumeDiff = snapshot.rows.reduce((sum, row) => sum + toNumber(row.volume), 0) - previousRows.reduce((sum, row) => sum + toNumber(row.volume), 0);
                const direction = previousDate ? (volumeDiff > 0 ? '淨加碼' : (volumeDiff < 0 ? '淨減碼' : '持平')) : '資料不足';
                return {code, category: getEtfCategory(code), count: weights.length, top10, hhi, risk, direction, date: snapshot.latestDate || '-'};
            });
            const highRisk = stats.filter(item => item.top10 >= 50).length;
            const averageTop10 = stats.length ? stats.reduce((sum, item) => sum + item.top10, 0) / stats.length : 0;
            const averageHhi = stats.length ? stats.reduce((sum, item) => sum + item.hhi, 0) / stats.length : 0;
            document.getElementById('riskKpiCards').innerHTML = [
                ['分析 ETF', stats.length, '檔', 'text-primary'],
                ['平均前十大權重', `${averageTop10.toFixed(2)}%`, '', 'text-info'],
                ['高集中度 ETF', highRisk, '檔', 'text-danger'],
                ['平均 HHI', averageHhi.toFixed(4), '集中度指標', 'text-secondary']
            ].map(item => `<div class="col-6 col-xl-3"><div class="meta-card"><div class="meta-label">${item[0]}</div><div class="meta-value ${item[3]}">${item[1]} ${item[2]}</div></div></div>`).join('');
            document.getElementById('riskRankingBody').innerHTML = stats.sort((a, b) => b.top10 - a.top10).map(item => `<tr>
                <td class="font-monospace fw-bold">${item.code} <span class="text-muted small">${getEtfName(item.code)}</span></td>
                <td>${categoryBadgeHtml(item.category)}</td><td class="text-end">${item.count}</td>
                <td class="text-end">${item.top10.toFixed(2)}%</td><td class="text-end ${item.direction === '淨加碼' ? 'text-danger' : (item.direction === '淨減碼' ? 'text-success' : 'text-secondary')}">${item.direction}</td>
                <td class="${item.top10 >= 50 ? 'text-danger' : 'text-secondary'}">${item.risk}</td>
            </tr>`).join('') || '<tr><td colspan="6" class="text-center text-muted">無資料</td></tr>';
            const riskBox = document.getElementById('geminiRiskInsight');
            if (riskBox) riskBox.innerText = geminiInsight || '目前沒有 Gemini 分析結果。';
        }

        function renderQualityAnalysis() {
            const etfs = sortEtfCodes([...new Set(globalRawData.map(row => row.etf))]);
            let usable = 0, warning = 0, latestDates = new Set();
            const rows = etfs.map(code => {
                const snapshot = latestEtfSnapshot(code);
                const totalWeight = snapshot.rows.reduce((sum, row) => sum + toNumber(row.weight), 0);
                snapshot.dates.forEach(date => latestDates.add(date));
                const ok = snapshot.dates.length >= 2 && totalWeight > 85 && totalWeight <= 105;
                if (ok) usable += 1; else warning += 1;
                return `<tr><td class="font-monospace fw-bold">${code}</td><td>${categoryBadgeHtml(getEtfCategory(code))}</td><td>${snapshot.latestDate || '-'}</td><td class="text-end">${snapshot.rows.length}</td><td class="text-end">${totalWeight.toFixed(2)}%</td><td class="${ok ? 'text-success' : 'text-warning'}">${ok ? '可比較' : (snapshot.dates.length < 2 ? '交易日不足' : '權重需檢查')}</td></tr>`;
            });
            document.getElementById('qualityKpiCards').innerHTML = [
                ['ETF 總數', etfs.length, '檔', 'text-primary'], ['可比較', usable, '檔', 'text-success'],
                ['需檢查', warning, '檔', 'text-warning'], ['資料日期數', latestDates.size, '日', 'text-secondary']
            ].map(item => `<div class="col-6 col-xl-3"><div class="meta-card"><div class="meta-label">${item[0]}</div><div class="meta-value ${item[3]}">${item[1]} ${item[2]}</div></div></div>`).join('');
            document.getElementById('qualityTableBody').innerHTML = rows.join('') || '<tr><td colspan="6" class="text-center text-muted">無資料</td></tr>';
        }

        function getEtfPriceSeries(etfCode) {
            const normalizedCode = String(etfCode).replace(/^0+/, '') || '0';
            const historyKey = Object.keys(priceHistoryData).find(key => (String(key).replace(/^0+/, '') || '0') === normalizedCode);
            const history = priceHistoryData[etfCode] || (historyKey ? priceHistoryData[historyKey] : {}) || {};
            return Object.keys(history)
                .map(date => ({ date, price: toNumber(history[date]) }))
                .filter(item => item.price > 0)
                .sort((a, b) => new Date(a.date) - new Date(b.date));
        }

        function getEtfReturnAndYield(etfCode) {
            const quote = getLiveQuote(etfCode);
            const series = getEtfPriceSeries(etfCode);
            const currentPrice = quote.price > 0 ? quote.price : (series.length ? series[series.length - 1].price : 0);
            const periods = {};
            const sources = [];

            [1, 5, 20, 60, 240].forEach(days => {
                let result = null;
                if (days === 1 && quote.changePct !== null) {
                    result = quote.changePct;
                    sources.push('證交所當日');
                } else if (currentPrice > 0 && series.length >= days) {
                    const base = series[series.length - days].price;
                    if (base > 0) result = (currentPrice / base - 1) * 100;
                    sources.push('Yahoo含息還原價');
                }
                periods[days] = result;
            });

            // 240日年化報酬（含息）
            let annualizedReturn = null;
            if (periods[240] !== null) {
                annualizedReturn = (Math.pow(1 + periods[240] / 100, 252 / 240) - 1) * 100;
            }

            // YTD：以當年第一個交易日之還原收盤價為基準計算含息報酬。
            let ytdResult = null;
            if (currentPrice > 0 && series.length) {
                const currentYear = new Date().getFullYear();
                const ytdBase = series.find(item => new Date(item.date).getFullYear() === currentYear);
                if (ytdBase && ytdBase.price > 0) ytdResult = (currentPrice / ytdBase.price - 1) * 100;
            }
            periods.YTD = ytdResult;

            // 全站統一殖利率口徑（選項 A）：ETF 近一年實際配息殖利率 = 近一年累積現金股利 ÷ 最新市價 × 100%
            // 優先採用 Yahoo Finance 近 365 日除息紀錄，其次才用爬蟲統計表，避免部分季配/月配漏計。
            const yahooDiv = etfTtmDivData ? etfTtmDivData[etfCode] : null;
            const crawlerDiv = (dividendCalendarRaw && dividendCalendarRaw.etf_dividends)
                ? (dividendCalendarRaw.etf_dividends[etfCode] || dividendCalendarRaw.etf_dividends[String(etfCode).replace(/^0+/, '')])
                : null;
            const ttmCash = (yahooDiv && toNumber(yahooDiv.ttm_cash_dividend) > 0)
                ? toNumber(yahooDiv.ttm_cash_dividend)
                : (crawlerDiv ? toNumber(crawlerDiv.ttm_cash_dividend) : 0);
            const ttmCount = (yahooDiv && toNumber(yahooDiv.ttm_cash_dividend) > 0)
                ? toNumber(yahooDiv.dividend_count)
                : (crawlerDiv ? toNumber(crawlerDiv.dividend_count) : 0);
            let etfYield = null;
            if (ttmCash > 0) {
                if (currentPrice > 0) {
                    etfYield = (ttmCash / currentPrice) * 100;
                } else if (crawlerDiv && toNumber(crawlerDiv.dividend_yield) > 0) {
                    etfYield = toNumber(crawlerDiv.dividend_yield);
                }
            }

            return {
                periods,
                annualizedReturn,
                etfYield,
                ttmDividend: ttmCash,
                ttmDividendCount: ttmCount,
                currentPriceForYield: currentPrice,
                returnSource: sources.length ? [...new Set(sources)].join('、') : '無價格資料',
                latestDate: latestEtfSnapshot(etfCode).latestDate || '無資料'
            };
        }

        function renderReturnYieldRanking() {
            const category = document.getElementById('rankingCategoryFilter')?.value || 'all';
            const sortType = document.getElementById('rankingSortType')?.value || 'return';
            const codes = sortEtfCodes([...new Set(globalRawData.map(row => row.etf))])
                .filter(code => category === 'all' || getEtfCategory(code) === category);
            const rows = codes.map(code => ({
                code,
                category: getEtfCategory(code),
                name: getEtfName(code),
                quote: getLiveQuote(code),
                ...getEtfReturnAndYield(code)
            }));
            rows.sort((a, b) => sortType === 'yield'
                ? (b.etfYield ?? -1) - (a.etfYield ?? -1) || (b.periods[20] ?? -Infinity) - (a.periods[20] ?? -Infinity)
                : (b.periods[1] ?? -Infinity) - (a.periods[1] ?? -Infinity) || (b.etfYield ?? -1) - (a.etfYield ?? -1));

            const returnValues = rows.filter(row => row.periods[1] !== null);
            const yieldValues = rows.filter(row => row.etfYield !== null && row.etfYield > 0);
            const bestReturn = returnValues[0];
            const bestYield = [...yieldValues].sort((a, b) => b.etfYield - a.etfYield)[0];
            document.getElementById('rankingKpiCards').innerHTML = [
                ['排名 ETF', rows.length, '檔', 'text-primary'],
                ['最高當日報酬', bestReturn ? `${bestReturn.periods[1] >= 0 ? '+' : ''}${bestReturn.periods[1].toFixed(2)}%` : '無資料', bestReturn ? bestReturn.code : '', 'text-danger'],
                ['最高近一年配息殖利率', bestYield ? `${bestYield.etfYield.toFixed(2)}%` : '無資料', bestYield ? bestYield.code : '', 'text-success'],
                ['有配息殖利率資料', yieldValues.length, '檔', 'text-info']
            ].map(item => `<div class="col-6 col-xl-3"><div class="meta-card"><div class="meta-label">${item[0]}</div><div class="meta-value ${item[3]}">${item[1]}</div><div class="small text-muted mt-1">${item[2] ? `ETF ${item[2]}` : ''}</div></div></div>`).join('');

            document.getElementById('returnRankingBody').innerHTML = rows.map((row, index) => {
                const yieldText = row.etfYield !== null ? `${row.etfYield.toFixed(2)}%` : '<span class="text-muted fw-normal">無資料</span>';
                const periodCells = [1, 5, 20, 60, 240].map(days => {
                    const value = row.periods[days];
                    const text = value === null ? '<span class="text-muted fw-normal">無資料</span>' : `${value >= 0 ? '+' : ''}${value.toFixed(2)}%`;
                    const color = value > 0 ? 'text-danger' : (value < 0 ? 'text-success' : 'text-secondary');
                    return `<td class="text-end fw-bold ${color}">${text}</td>`;
                }).join('');
                const annVal = row.annualizedReturn;
                const annText = annVal === null ? '<span class="text-muted fw-normal">無資料</span>' : `${annVal >= 0 ? '+' : ''}${annVal.toFixed(2)}%`;
                const annColor = annVal > 0 ? 'text-danger' : (annVal < 0 ? 'text-success' : 'text-secondary');
                const ytdVal = row.periods.YTD;
                const ytdText = ytdVal === null ? '<span class="text-muted fw-normal">無資料</span>' : `${ytdVal >= 0 ? '+' : ''}${ytdVal.toFixed(2)}%`;
                const ytdColor = ytdVal > 0 ? 'text-danger' : (ytdVal < 0 ? 'text-success' : 'text-secondary');
                return `<tr>
                    <td><span class="badge bg-light text-secondary me-2">${index + 1}</span><b class="font-monospace">${row.code}</b> <span class="text-muted small">${row.name}</span></td>
                    <td>${categoryBadgeHtml(row.category)}</td>
                    ${periodCells}
                    <td class="text-end fw-bold ${annColor}">${annText}</td>
                    <td class="text-end fw-bold ${ytdColor}">${ytdText}</td>
                    <td class="text-end text-success fw-bold">${yieldText}</td>
                    <td class="small text-muted">${row.returnSource}；持股日期 ${row.latestDate}</td>
                </tr>`;
            }).join('') || '<tr><td colspan="11" class="text-center text-muted">目前沒有可排名資料</td></tr>';
        }

        function renderBeginnerFinder() {
            const category = document.getElementById('beginnerCategory')?.value || 'all';
            const minYield = toNumber(document.getElementById('beginnerYield')?.value || 0);
            const maxConcentration = toNumber(document.getElementById('beginnerConcentration')?.value || 100);
            const codes = sortEtfCodes([...new Set(globalRawData.map(row => row.etf))])
                .filter(code => category === 'all' || getEtfCategory(code) === category);
            const candidates = codes.map(code => {
                const snapshot = latestEtfSnapshot(code).rows;
                const weights = snapshot.map(row => toNumber(row.weight)).sort((a, b) => b - a);
                const top10 = weights.slice(0, 10).reduce((sum, value) => sum + value, 0);
                const performance = getEtfReturnAndYield(code);
                const etfYield = performance.etfYield;
                const return20 = performance.periods[20];
                const meetsYield = etfYield !== null && etfYield >= minYield;
                const meetsConcentration = top10 <= maxConcentration;
                const score = (meetsYield ? 1 : 0) + (meetsConcentration ? 1 : 0) + (return20 !== null && return20 >= 0 ? 1 : 0);
                const reasons = [];
                if (meetsYield && minYield > 0) reasons.push('配息殖利率達門檻');
                if (meetsConcentration && maxConcentration < 100) reasons.push('前十大較分散');
                if (return20 !== null && return20 >= 0) reasons.push('20日含息報酬為正');
                return { code, category: getEtfCategory(code), yield: etfYield, ttmDividend: performance.ttmDividend, priceForYield: performance.currentPriceForYield, top10, return20, score, reason: reasons.join('、') || '可回到單檔頁查看持股與風險' };
            }).filter(item => (minYield === 0 || (item.yield !== null && item.yield >= minYield)) && item.top10 <= maxConcentration)
              .sort((a, b) => b.score - a.score || (b.yield ?? -1) - (a.yield ?? -1) || b.top10 - a.top10);
            const validYieldItems = candidates.filter(item => item.yield !== null);
            const averageYield = validYieldItems.length ? validYieldItems.reduce((sum, item) => sum + item.yield, 0) / validYieldItems.length : null;
            document.getElementById('beginnerKpiCards').innerHTML = [
                ['符合 ETF', candidates.length, '檔', 'text-primary'],
                ['平均近一年配息殖利率', averageYield !== null ? `${averageYield.toFixed(2)}%` : '無資料', '', 'text-success'],
                ['最高篩選分數', candidates.length ? candidates[0].score : 0, '/ 3', 'text-warning'],
                ['篩選原則', '配息殖利率／分散／趨勢', '', 'text-info']
            ].map(item => `<div class="col-6 col-xl-3"><div class="meta-card"><div class="meta-label">${item[0]}</div><div class="meta-value ${item[3]}">${item[1]} ${item[2]}</div></div></div>`).join('');
            document.getElementById('beginnerFinderBody').innerHTML = candidates.map(item => {
                const yieldTitle = item.yield !== null ? `近一年累積配息 $${item.ttmDividend.toFixed(2)} ÷ 市價 $${item.priceForYield.toFixed(2)}` : '近一年無現金配息紀錄';
                const yieldText = item.yield !== null ? `<span title="${yieldTitle}">${item.yield.toFixed(2)}%</span>` : '<span class="text-muted fw-normal">無資料</span>';
                const returnText = item.return20 === null ? '<span class="text-muted fw-normal">無資料</span>' : `${item.return20 >= 0 ? '+' : ''}${item.return20.toFixed(2)}%`;
                const returnClass = item.return20 > 0 ? 'text-danger' : (item.return20 < 0 ? 'text-success' : 'text-secondary');
                return `<tr><td class="font-monospace fw-bold">${item.code} <span class="text-muted small">${getEtfName(item.code)}</span></td><td>${categoryBadgeHtml(item.category)}</td><td class="text-end"><span class="badge bg-primary">${item.score} / 3</span></td><td class="text-end text-success fw-bold">${yieldText}</td><td class="text-end">${item.top10.toFixed(2)}%</td><td class="text-end fw-bold ${returnClass}">${returnText}</td><td class="small text-muted">${item.reason}</td></tr>`;
            }).join('') || '<tr><td colspan="7" class="text-center text-muted py-4">目前沒有符合條件的 ETF，請放寬篩選條件。</td></tr>';
        }

        function renderOverlapAnalysis() {
            const map = {};
            const etfs = sortEtfCodes([...new Set(globalRawData.map(row => row.etf))]);
            etfs.forEach(code => {
                const snapshot = latestEtfSnapshot(code);
                snapshot.rows.forEach(row => {
                    if (!map[row.stock]) map[row.stock] = {code: row.stock, name: row.name || row.stock, etfs: new Set(), categories: new Set(), weights: []};
                    map[row.stock].etfs.add(code); map[row.stock].categories.add(getEtfCategory(code)); map[row.stock].weights.push(toNumber(row.weight));
                });
            });
            const stocks = Object.values(map).sort((a, b) => b.etfs.size - a.etfs.size || b.categories.size - a.categories.size).slice(0, 100);
            document.getElementById('overlapKpiCards').innerHTML = [
                ['重疊個股', Object.keys(map).length, '檔', 'text-primary'],
                ['最大涵蓋 ETF', stocks[0]?.etfs.size || 0, '檔', 'text-danger'],
                ['跨分類個股', Object.values(map).filter(item => item.categories.size > 1).length, '檔', 'text-success'],
                ['排行上限', stocks.length, '檔', 'text-secondary']
            ].map(item => `<div class="col-6 col-xl-3"><div class="meta-card"><div class="meta-label">${item[0]}</div><div class="meta-value ${item[3]}">${item[1]} ${item[2]}</div></div></div>`).join('');
            document.getElementById('overlapTableBody').innerHTML = stocks.map((item, index) => `<tr><td>${index + 1}</td><td class="fw-bold">${item.code} <span class="text-muted small">${item.name}</span></td><td class="text-end">${item.etfs.size}</td><td class="text-end">${item.categories.size}</td><td class="text-end">${(item.weights.reduce((a, b) => a + b, 0) / item.weights.length).toFixed(2)}%</td><td>${[...item.categories].map(categoryBadgeHtml).join(' ')}</td></tr>`).join('') || '<tr><td colspan="6" class="text-center text-muted">無資料</td></tr>';
        }

        function isNormalStock(code, name) {
            let meta = ["昨收價", "漲跌", "市價", "股數", "股數", "規模", "折溢價", "昨收", "UNDEFINED", "NULL"];
            if (!code || code.trim() === "") return false;
            
            let cleanCode = String(code).trim();
            let cleanName = name ? String(name).trim() : "";
            
            if (meta.includes(cleanCode) || (cleanName && meta.includes(cleanName))) return false;
            
            let cashEx = [
                "DA_", "CASH", "C_", "PFUR_", "USD", "TWD", "NTD", "現金", "應付", "應收", "保證金", "期貨",
                "RDI", "DR_", "RECEIVABLES", "DIVIDENDS", "DISPOSAL", "INVESTMENTS", "權證", "型購", "型售","買權","賣權","TWSE"
            ];
            
            let upperCode = cleanCode.toUpperCase();
            let upperName = cleanName.toUpperCase();
            if (cashEx.some(k => upperCode.includes(k.toUpperCase()) || upperName.includes(k.toUpperCase()))) return false;
            
            if (/^[GBAHF][A-Z0-9]{5}$/.test(upperCode)) {
                return false;
            }
            return true;
        }

        function downloadTableCsv(tbodyId, filename) {
            const tbody = document.getElementById(tbodyId);
            if (!tbody) return;
            const table = tbody.closest('table');
            if (!table) return;
            const rows = Array.from(table.querySelectorAll('tr'));
            const csv = rows.map(row => Array.from(row.cells).map(cell => {
                const text = cell.innerText.replace(/\\s+/g, ' ').trim().replace(/"/g, '""');
                return `"${text}"`;
            }).join(',')).join('\\n');
            const blob = new Blob(["\\uFEFF" + csv], {type: 'text/csv;charset=utf-8;'});
            const url = URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = url;
            link.download = filename;
            document.body.appendChild(link);
            link.click();
            link.remove();
            URL.revokeObjectURL(url);
        }

        function downloadCompareAllCsv() {
            const coreRows = Array.from(document.querySelectorAll('#compareCoreTableBody tr'));
            const uniqueRows = Array.from(document.querySelectorAll('#compareUniqueTableBody tr'));
            const headerCells = Array.from(document.querySelectorAll('#compareCoreTableHeader th')).map(cell => cell.innerText.trim());
            const rows = [['區分', ...headerCells]];
            coreRows.forEach(row => rows.push(['共同核心', ...Array.from(row.cells).map(cell => cell.innerText.trim())]));
            uniqueRows.forEach(row => rows.push(['差異持股', ...Array.from(row.cells).map(cell => cell.innerText.trim())]));
            if (rows.length === 1) return;
            const csv = rows.map(row => row.map(value => `"${String(value).replace(/"/g, '""')}"`).join(',')).join('\\n');
            const blob = new Blob(["\\uFEFF" + csv], {type: 'text/csv;charset=utf-8;'});
            const url = URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = url; link.download = 'etf_compare_all_holdings.csv';
            document.body.appendChild(link); link.click(); link.remove(); URL.revokeObjectURL(url);
        }

        let etfRowsByEtf = {};
        let etfDatesByEtf = {};
        let stockRowsByIdentity = {};

        function buildGlobalIndexes() {
            etfRowsByEtf = {};
            etfDatesByEtf = {};
            stockRowsByIdentity = {};
            globalRawData.forEach(r => {
                if (!r) return;
                if (r.etf) {
                    if (!etfRowsByEtf[r.etf]) etfRowsByEtf[r.etf] = [];
                    etfRowsByEtf[r.etf].push(r);
                }
                const sKey = getRowSecurityKey(r);
                if (sKey) {
                    if (!stockRowsByIdentity[sKey]) stockRowsByIdentity[sKey] = [];
                    stockRowsByIdentity[sKey].push(r);
                }
            });
            Object.keys(etfRowsByEtf).forEach(etf => {
                const dates = [...new Set(etfRowsByEtf[etf].map(d => d.date))].sort((a, b) => new Date(a) - new Date(b));
                etfDatesByEtf[etf] = dates;
            });
        }

        function initDashboard() {
            buildGlobalIndexes();
            let etfSet = new Set(Object.keys(etfRowsByEtf));
            let sortedEtfs = sortEtfCodes(Array.from(etfSet));

            let listGroup = document.getElementById('etfListGroup');
            let compareContainer = document.getElementById('compareCheckboxContainer');
            let radarContainer = document.getElementById('radarCheckboxContainer');
            
            let listHtml = "";
            let compareHtml = "";
            let radarHtml = "";
            let homeHtml = "";

            sortedEtfs.forEach((etf, index) => {
                let mappedName = getEtfName(etf);
                let category = getEtfCategory(etf);
                listHtml += `<button class="list-group-item list-group-item-action etf-item-btn font-monospace" data-category="${category}" id="btn-etf-${etf}" onclick="selectEtf('${etf}')"><i class="bi bi-box-se me-2 text-primary"></i><b>${etf}</b> <span class="text-muted small ms-1">${mappedName}</span></button>`;
                compareHtml += `<div class="form-check form-check-inline compare-etf-item" data-category="${category}"><input class="form-check-input" type="checkbox" value="${etf}" id="chk-${etf}" onchange="renderCompareMatrix()"><label class="form-check-label font-monospace" for="chk-${etf}"><b>${etf}</b> <span class="text-muted small">${mappedName}</span></label></div>`;
                
                if (isActiveEtf(etf)) {
                    radarHtml += `<div class="form-check form-check-inline radar-etf-item" data-category="${category}"><input class="form-check-input radar-cb" type="checkbox" value="${etf}" id="radar-chk-${etf}" onchange="calculateRadarConsensus()"><label class="form-check-label font-monospace" for="radar-chk-${etf}"><b>${etf}</b> <span class="text-muted small">${mappedName}</span></label></div>`;
                }

                let quote = getLiveQuote(etf);
                let price = quote.price > 0 ? quote.price.toFixed(2) : "無資料";
                let changePct = quote.changePct === null ? null : quote.changePct.toFixed(2);
                let estimatedNav = getEstimatedNav(etf);
                let navText = estimatedNav.value > 0
                    ? `${estimatedNav.value.toFixed(2)}<span class="nav-source-badge ${estimatedNav.badgeClass}">${estimatedNav.badgeText}</span>`
                    : `<span class="text-muted small">無資料</span>`;
                
                let styleColor = "";
                if(changePct !== null && toNumber(changePct) > 0) styleColor = "text-danger fw-bold";
                if(changePct !== null && toNumber(changePct) < 0) styleColor = "text-success fw-bold";
                let displayChange = changePct !== null ? (toNumber(changePct) > 0 ? `+${changePct}%` : `${changePct}%`) : '<span class="text-muted fw-normal">無資料</span>';

                let etfData = etfRowsByEtf[etf] || [];
                let sortedDates = etfDatesByEtf[etf] || [];
                let latestDate = sortedDates[sortedDates.length - 1];
                let latestRows = etfData.filter(d => d.date === latestDate);

                let stocks = latestRows.filter(r => isNormalStock(r.stock, r.name));
                let totalTwWeightPer = 0;
                let totalTwWeightPbr = 0;
                let weightedPerSum = 0;
                let weightedPbrSum = 0;

                stocks.forEach(r => {
                    let perVal = r.per ? Number(r.per) : 0;
                    let pbrVal = r.pbr ? Number(r.pbr) : 0;
                    let w = Number(r.weight);
                    
                    if (perVal > 0) {
                        weightedPerSum += perVal * w;
                        totalTwWeightPer += w;
                    }
                    if (pbrVal > 0) {
                        weightedPbrSum += pbrVal * w;
                        totalTwWeightPbr += w;
                    }
                });

                let weightedPer = totalTwWeightPer > 0 ? (weightedPerSum / totalTwWeightPer).toFixed(2) : "無資料";
                let weightedPbr = totalTwWeightPbr > 0 ? (weightedPbrSum / totalTwWeightPbr).toFixed(2) : "無資料";

                const disc = discountMap[etf];
                const flow = sharesFlowMap[etf];
                let ratioHtml = '<span class="text-muted small">無資料</span>';
                let statusBadge = '<span class="badge bg-light text-muted">無資料</span>';
                if (disc && disc.nav > 0) {
                    let rVal = Number(disc.ratio || 0);
                    let rCol = rVal > 0 ? "text-danger" : (rVal < 0 ? "text-success" : "text-muted");
                    ratioHtml = `<span class="fw-bold font-monospace ${rCol}">${rVal > 0 ? '+' : ''}${rVal.toFixed(2)}%</span>`;
                    let bClass = "bg-secondary";
                    if (disc.status && disc.status.includes("嚴重溢價")) bClass = "bg-danger";
                    else if (disc.status && disc.status.includes("嚴重折價")) bClass = "bg-success";
                    else if (disc.status && disc.status.includes("溢價")) bClass = "bg-warning text-dark";
                    else if (disc.status && disc.status.includes("折價")) bClass = "bg-info text-dark";
                    statusBadge = `<span class="badge ${bClass}">${disc.status}</span>`;
                }
                let aumText = (flow && flow.aum_billion > 0) ? `${Number(flow.aum_billion).toLocaleString()}` : "無資料";
                const navTitle = estimatedNav.source;
                const ratioTitle = disc
                    ? `折溢價率 = (市價 - 淨值) ÷ 淨值 × 100%${disc.time ? `，資料時間：${disc.time}` : ''}`
                    : '目前沒有官方折溢價資料';

                homeHtml += `<tr data-category="${category}" data-change="${quote.changePct === null ? 0 : quote.changePct}" data-price="${quote.price || 0}">
                    <td data-label="ETF代號" class="font-monospace fw-bold">${etf}</td>
                    <td data-label="ETF名稱" class="fw-bold text-secondary" title="${mappedName}">${mappedName}</td>
                    <td data-label="分類">${categoryBadgeHtml(category)}</td>
                    <td data-label="現價" class="font-monospace fw-bold">${price}</td>
                    <td data-label="漲跌幅" class="font-monospace ${styleColor}">${displayChange}</td>
                    <td data-label="即時淨值" class="font-monospace fw-bold text-primary" title="${navTitle}">${navText}</td>
                    <td data-label="折溢價(%)" title="${ratioTitle}">${ratioHtml}</td>
                    <td data-label="狀態" class="text-center">${statusBadge}</td>
                    <td data-label="資產規模(億)" class="font-monospace">${aumText}</td>
                    <td data-label="加權本益比" class="font-monospace fw-bold text-info">${weightedPer}</td>
                    <td data-label="加權股淨比" class="font-monospace fw-bold text-teal" style="color: #319795 !important;">${weightedPbr}</td>
                </tr>`;
            });

            listGroup.innerHTML = listHtml;
            compareContainer.innerHTML = compareHtml;
            if(radarContainer) radarContainer.innerHTML = radarHtml;
            document.getElementById('homeTableBody').innerHTML = homeHtml;
            const appUpdatedAtEl = document.getElementById('appUpdatedAt');
            const glossaryUpdatedEl = document.getElementById('glossaryUpdatedAt');
            if (appUpdatedAtEl) {
                if (appUpdatedAt) {
                    const displayTime = String(appUpdatedAt)
                        .replace('T', ' ')
                        .replace(/\\+00:00$/, '');
                    appUpdatedAtEl.innerText = `資料快照更新：${displayTime}`;
                    appUpdatedAtEl.title = '此時間為預先產生的網頁資料快照時間';
                    if (glossaryUpdatedEl) glossaryUpdatedEl.innerText = displayTime;
                } else {
                    appUpdatedAtEl.innerText = '資料快照更新：無資料';
                    if (glossaryUpdatedEl) glossaryUpdatedEl.innerText = '無資料';
                }
            }
            const geminiBox = document.getElementById('geminiInsightText');
            if (geminiBox) geminiBox.innerText = geminiInsight || '目前沒有 Gemini 分析結果。';
            const geminiEtfBox = document.getElementById('geminiEtfInsight');
            if (geminiEtfBox) geminiEtfBox.innerText = geminiInsight || '目前沒有 Gemini 分析結果。';
            const geminiStockBox = document.getElementById('geminiStockInsight');
            if (geminiStockBox) geminiStockBox.innerText = geminiInsight || '目前沒有 Gemini 分析結果。';
            renderCategorySummary();
            applyHomeFilters();
            renderDiscountPremiumView();
            renderDividendCalendarView();
            renderInstitutionalView();
            renderSharesFlowView();

            if(sortedEtfs.length > 0) {
                selectEtf(sortedEtfs[0]);
            }
        }

        function categoryMatches(element, selectedCategory) {
            return selectedCategory === 'all' || element.dataset.category === selectedCategory;
        }

        function setHomeCategory(selected, button) {
            document.querySelectorAll('#homeCategoryTabs .category-tab').forEach(tab => tab.classList.remove('active'));
            if (button) button.classList.add('active');
            activeHomeCategory = selected;
            filterHomeByCategory(selected);
        }

        let activeHomeCategory = 'all';

        function filterHomeByCategory(selected = 'all') {
            activeHomeCategory = selected;
            applyHomeFilters();
        }

        function applyHomeFilters() {
            const body = document.getElementById('homeTableBody');
            if (!body) return;
            const query = (document.getElementById('homeEtfSearch')?.value || '').trim().toUpperCase();
            const sortType = document.getElementById('homeSortSelect')?.value || 'default';
            const rows = Array.from(body.querySelectorAll('tr'));
            const visible = rows.filter(row => {
                const categoryOk = activeHomeCategory === 'all' || row.dataset.category === activeHomeCategory;
                const textOk = !query || row.innerText.toUpperCase().includes(query);
                row.style.display = categoryOk && textOk ? '' : 'none';
                return categoryOk && textOk;
            });
            if (sortType !== 'default') {
                visible.sort((a, b) => {
                    if (sortType === 'name') return a.cells[1].innerText.localeCompare(b.cells[1].innerText, 'zh-Hant');
                    if (sortType === 'changeDesc') return Number(b.dataset.change || 0) - Number(a.dataset.change || 0);
                    if (sortType === 'changeAsc') return Number(a.dataset.change || 0) - Number(b.dataset.change || 0);
                    if (sortType === 'priceDesc') return Number(b.dataset.price || 0) - Number(a.dataset.price || 0);
                    return 0;
                });
                visible.forEach(row => body.appendChild(row));
            }
            const status = document.getElementById('homeFilterStatus');
            if (status) status.innerText = `顯示 ${visible.length} / ${rows.length} 檔 ETF${query ? `｜搜尋：${query}` : ''}`;
        }

        function renderCategorySummary() {
            const categoryStats = {};
            CATEGORY_ORDER.forEach(category => {
                categoryStats[category] = {
                    etfs: 0,
                    holdingRows: 0,
                    latestDates: new Set(),
                    stocks: {}
                };
            });

            const etfCodes = sortEtfCodes([...new Set(globalRawData.map(row => row.etf))]);
            etfCodes.forEach(code => {
                const category = getEtfCategory(code);
                if (!categoryStats[category]) return;
                const data = globalRawData.filter(row => row.etf === code);
                const dates = [...new Set(data.map(row => row.date))].sort((a, b) => new Date(a) - new Date(b));
                if (!dates.length) return;
                const latestDate = dates[dates.length - 1];
                const latestRows = data.filter(row => row.date === latestDate && isNormalStock(row.stock, row.name));
                const stats = categoryStats[category];
                stats.etfs += 1;
                stats.holdingRows += latestRows.length;
                stats.latestDates.add(latestDate);
                latestRows.forEach(row => {
                    const key = row.stock;
                    if (!stats.stocks[key]) {
                        stats.stocks[key] = { name: row.name || row.stock, count: 0 };
                    }
                    stats.stocks[key].count += 1;
                });
            });

            const html = CATEGORY_ORDER.map(category => {
                const stats = categoryStats[category];
                const averageHoldings = stats.etfs ? (stats.holdingRows / stats.etfs).toFixed(1) : '0.0';
                const topStocks = Object.entries(stats.stocks)
                    .sort((a, b) => b[1].count - a[1].count)
                    .slice(0, 3)
                    .map(([code, item]) => `${code}（${item.count} 檔）`)
                    .join('、') || '無資料';
                const latestDate = [...stats.latestDates].sort().pop() || '無資料';
                return `<div class="col-12 col-md-6 col-xl-3">
                    <div class="card h-100 p-3">
                        <div class="d-flex justify-content-between align-items-center mb-2">
                            ${categoryBadgeHtml(category)}
                            <span class="text-muted small">${stats.etfs} 檔 ETF</span>
                        </div>
                        <div class="small text-muted">平均成分股數：<b>${averageHoldings}</b></div>
                        <div class="small text-muted">最新資料：<b>${latestDate}</b></div>
                        <div class="small text-muted mt-1">最常見成分股：<b>${topStocks}</b></div>
                    </div>
                </div>`;
            }).join('');
            document.getElementById('categorySummary').innerHTML = html;
        }

        function renderRelationAnalysis() {
            const selectedCategory = document.getElementById('relationCategoryFilter').value;
            const allCodes = sortEtfCodes([...new Set(globalRawData.map(row => row.etf))]);
            const selectedCodes = allCodes.filter(code => selectedCategory === 'all' || getEtfCategory(code) === selectedCategory);
            const stockMap = {};
            const coverage = {};
            CATEGORY_ORDER.forEach(category => {
                coverage[category] = { etfs: 0, holdings: 0, dates: [] };
            });

            selectedCodes.forEach(code => {
                const category = getEtfCategory(code);
                const data = globalRawData.filter(row => row.etf === code);
                const dates = [...new Set(data.map(row => row.date))].sort((a, b) => new Date(a) - new Date(b));
                if (!dates.length || !coverage[category]) return;
                const latestDate = dates[dates.length - 1];
                const latestRows = data.filter(row => row.date === latestDate && isNormalStock(row.stock, row.name));
                coverage[category].etfs += 1;
                coverage[category].holdings += latestRows.length;
                coverage[category].dates.push(latestDate);

                latestRows.forEach(row => {
                    if (!stockMap[row.stock]) {
                        stockMap[row.stock] = {
                            code: row.stock,
                            name: row.name || row.stock,
                            etfs: new Set(),
                            categories: new Set(),
                            totalWeight: 0
                        };
                    }
                    stockMap[row.stock].etfs.add(code);
                    stockMap[row.stock].categories.add(category);
                    stockMap[row.stock].totalWeight += toNumber(row.weight);
                });
            });

            const allStocks = Object.values(stockMap);
            const crossCategoryStocks = allStocks.filter(item => item.categories.size >= 2);
            const latestDate = selectedCodes.length
                ? [...new Set(globalRawData.filter(row => selectedCodes.includes(row.etf)).map(row => row.date))].sort().pop() || '-'
                : '-';

            document.getElementById('relationKpiCards').innerHTML = [
                ['納入 ETF', selectedCodes.length, '檔', 'text-primary'],
                ['最新成分股', allStocks.length, '檔', 'text-success'],
                ['跨類別共同持股', crossCategoryStocks.length, '檔', 'text-danger'],
                ['最新資料日期', latestDate, '', 'text-secondary']
            ].map(item => `<div class="col-6 col-xl-3"><div class="meta-card"><div class="meta-label">${item[0]}</div><div class="meta-value ${item[3]}">${item[1]} ${item[2]}</div></div></div>`).join('');

            const hotspotHtml = crossCategoryStocks
                .map(item => ({...item, averageWeight: item.etfs.size ? item.totalWeight / item.etfs.size : 0}))
                .sort((a, b) => b.categories.size - a.categories.size || b.averageWeight - a.averageWeight || b.totalWeight - a.totalWeight)
                .slice(0, 30)
                .map(item => `<tr>
                    <td class="fw-bold">${item.code} <span class="text-muted small">${item.name}</span></td>
                    <td>${item.categories.size} 類</td>
                    <td>${item.etfs.size} 檔</td>
                    <td class="text-end">${item.averageWeight.toFixed(2)}%</td>
                    <td class="text-end">${item.totalWeight.toFixed(2)}%</td>
                    <td>${[...item.categories].map(categoryBadgeHtml).join(' ')}</td>
                </tr>`).join('');
            document.getElementById('relationHotspotBody').innerHTML = hotspotHtml || '<tr><td colspan="6" class="text-center text-muted">目前沒有跨類別共同持股資料</td></tr>';

            const coverageHtml = CATEGORY_ORDER
                .filter(category => selectedCategory === 'all' || selectedCategory === category)
                .map(category => {
                    const item = coverage[category];
                    const average = item.etfs ? (item.holdings / item.etfs).toFixed(1) : '0.0';
                    const newest = item.dates.sort().pop() || '-';
                    return `<tr><td>${categoryBadgeHtml(category)}</td><td class="text-end">${item.etfs}</td><td class="text-end">${average}</td><td>${newest}</td></tr>`;
                }).join('');
            document.getElementById('relationCoverageBody').innerHTML = coverageHtml || '<tr><td colspan="4" class="text-center text-muted">無資料</td></tr>';
            renderOverlapAnalysis();
        }

        function filterEtfListByCategory() {
            const selected = document.getElementById('etfCategoryFilter').value;
            const query = (document.getElementById('etfListSearch')?.value || '').trim().toUpperCase();
            document.querySelectorAll('#etfListGroup .etf-item-btn').forEach(button => {
                const textOk = !query || button.innerText.toUpperCase().includes(query);
                button.style.display = categoryMatches(button, selected) && textOk ? '' : 'none';
            });
        }

        function filterRadarByCategory() {
            const selected = document.getElementById('radarCategoryFilter').value;
            document.querySelectorAll('#radarCheckboxContainer .radar-etf-item').forEach(item => {
                item.style.display = categoryMatches(item, selected) ? '' : 'none';
            });
        }

        function filterCompareByCategory() {
            const selected = document.getElementById('compareCategoryFilter').value;
            document.querySelectorAll('#compareCheckboxContainer .compare-etf-item').forEach(item => {
                const visible = categoryMatches(item, selected);
                item.style.display = visible ? '' : 'none';
            });
            renderCompareMatrix();
        }

        function resetCompareSelection() {
            document.querySelectorAll('#compareCheckboxContainer input[type="checkbox"]').forEach(input => input.checked = false);
            renderCompareMatrix();
        }

        function filterCompareBySearch() {
            const query = (document.getElementById('compareEtfSearch')?.value || '').trim().toUpperCase();
            document.querySelectorAll('#compareCheckboxContainer .compare-etf-item').forEach(item => {
                item.style.display = !query || item.innerText.toUpperCase().includes(query) ? '' : 'none';
            });
        }

        function setStockCategoryFilter(category) {
            const select = document.getElementById('stockCategoryFilter');
            if (!select) return;
            select.value = category || 'all';
            filterStockDistributionByCategory();
        }

        function filterStockDistributionByCategory() {
            const selected = document.getElementById('stockCategoryFilter')?.value || 'all';
            document.querySelectorAll('#stockDistBody tr, #stockDistBody2 tr, #stockCategorySummary > div').forEach(row => {
                const category = row.dataset.category || row.querySelector('[data-category]')?.dataset.category;
                row.style.display = selected === 'all' || category === selected ? '' : 'none';
            });
        }

        function selectAllRadar() {
            document.querySelectorAll('.radar-cb').forEach(cb => cb.checked = true);
            calculateRadarConsensus();
        }

        function clearAllRadar() {
            document.querySelectorAll('.radar-cb').forEach(cb => cb.checked = false);
            calculateRadarConsensus();
        }

        function toggleRadarCustomDates() {
            let type = document.getElementById('radarRangeType').value;
            document.getElementById('radarCustomDateGroup').style.display = (type === 'custom') ? 'block' : 'none';
        }

        function calculateRadarConsensus() {
            let checkedEtfs = Array.from(document.querySelectorAll('.radar-cb:checked')).map(cb => cb.value);
            if (checkedEtfs.length === 0) {
                document.getElementById('radarGoldBody').innerHTML = '<tr><td colspan="3" class="text-center text-muted">請先勾選上方欲納入分析的主動式 ETF 清單</td></tr>';
                document.getElementById('radarWarningBody').innerHTML = '<tr><td colspan="3" class="text-center text-muted">請先勾選上方欲納入分析的主動式 ETF 清單</td></tr>';
                document.getElementById('radarSummaryCards').innerHTML = '';
                document.getElementById('radarDirectionSummary').innerText = '請先選取主動型 ETF，再計算共識方向。';
                return;
            }

            let type = document.getElementById('radarRangeType').value;
            let goldMap = {}; 
            let warningMap = {}; 

            checkedEtfs.forEach(eCode => {
                let etfData = globalRawData.filter(d => d.etf === eCode);
                let dates = [...new Set(etfData.map(d => d.date))].sort((a,b) => new Date(a) - new Date(b));
                if(dates.length < 2) return;

                let dOld = null, dNew = dates[dates.length - 1];
                if (type === 'custom') {
                    dOld = document.getElementById('radarStartDate').value;
                    dNew = document.getElementById('radarEndDate').value;
                } else {
                    let offset = parseInt(type);
                    if(dates.length > offset) {
                        dOld = dates[dates.length - 1 - offset];
                    } else {
                        dOld = dates[0];
                    }
                }

                if(!dOld || !dNew) return;

                let oldRows = etfData.filter(d => d.date === dOld);
                let newRows = etfData.filter(d => d.date === dNew);

                let allStocks = [...new Set([...oldRows.map(r=>r.stock), ...newRows.map(r=>r.stock)])].filter(s => {
                    let match = newRows.find(x=>x.stock===s) || oldRows.find(x=>x.stock===s);
                    return match ? isNormalStock(match.stock, match.name) : false;
                });

                allStocks.forEach(sCode => {
                    let oRow = oldRows.find(x => x.stock === sCode);
                    let nRow = newRows.find(x => x.stock === sCode);
                    let oVol = oRow ? Number(oRow.volume) : 0;
                    let nVol = nRow ? Number(nRow.volume) : 0;
                    let diff = nVol - oVol;

                    let sName = nRow ? nRow.name : (oRow ? oRow.name : "未知股票");
                    let token = sCode + "||" + sName;

                    if (diff > 0) {
                        if(!goldMap[token]) goldMap[token] = [];
                        goldMap[token].push(eCode);
                    } else if (diff < 0 || (oVol > 0 && nVol === 0)) {
                        if(!warningMap[token]) warningMap[token] = [];
                        warningMap[token].push(eCode);
                    }
                });
            });

            let goldArray = Object.keys(goldMap).map(k => {
                let [code, name] = k.split("||");
                return { code: code, name: name, etfs: goldMap[k] };
            }).sort((a,b) => b.etfs.length - a.etfs.length);

            let warningArray = Object.keys(warningMap).map(k => {
                let [code, name] = k.split("||");
                return { code: code, name: name, etfs: warningMap[k] };
            }).sort((a,b) => b.etfs.length - a.etfs.length);

            let totalChecked = checkedEtfs.length;

            let goldHtml = goldArray.map(x => {
                let listChips = x.etfs.map(e => `<span class="badge bg-light text-danger border me-1"><b>${e}</b></span>`).join('');
                let strengthPct = Math.round((x.etfs.length / totalChecked) * 100);
                return `<tr>
                    <td class="fw-bold">${x.code} <span class="text-muted small fw-normal ms-1">${x.name}</span></td>
                    <td class="text-end">
                      <span class="font-monospace fw-bold text-danger fs-6">${x.etfs.length} / ${totalChecked} 檔</span>
                      <div class="progress mt-1" style="height: 4px; background-color: #fee2e2;">
                        <div class="progress-bar bg-danger" role="progressbar" style="width: ${strengthPct}%"></div>
                      </div>
                    </td>
                    <td class="px-4">${listChips}</td>
                </tr>`;
            }).join('');

            let warningHtml = warningArray.map(x => {
                let listChips = x.etfs.map(e => `<span class="badge bg-light text-secondary border me-1"><b>${e}</b></span>`).join('');
                let strengthPct = Math.round((x.etfs.length / totalChecked) * 100);
                return `<tr>
                    <td class="fw-bold text-secondary">${x.code} <span class="text-muted small fw-normal ms-1">${x.name}</span></td>
                    <td class="text-end">
                      <span class="font-monospace fw-bold text-muted fs-6">${x.etfs.length} / ${totalChecked} 檔</span>
                      <div class="progress mt-1" style="height: 4px; background-color: #e2e8f0;">
                        <div class="progress-bar bg-secondary" role="progressbar" style="width: ${strengthPct}%"></div>
                      </div>
                    </td>
                    <td class="px-4">${listChips}</td>
                </tr>`;
            }).join('');

            document.getElementById('radarGoldBody').innerHTML = goldHtml || '<tr><td colspan="3" class="text-center text-muted">目前區間內無重疊加碼共識股</td></tr>';
            document.getElementById('radarWarningBody').innerHTML = warningHtml || '<tr><td colspan="3" class="text-center text-muted">目前區間內無重疊減持避險股</td></tr>';
            document.getElementById('radarSummaryCards').innerHTML = [
                ['分析 ETF', totalChecked, '檔', 'text-primary'],
                ['加碼共識股', goldArray.length, '檔', 'text-danger'],
                ['減碼警示股', warningArray.length, '檔', 'text-success'],
                ['方向比', `${goldArray.length}:${warningArray.length}`, '加碼／減碼', 'text-secondary']
            ].map(item => `<div class="col-6 col-xl-3"><div class="meta-card"><div class="meta-label">${item[0]}</div><div class="meta-value ${item[3]}">${item[1]} ${item[2]}</div></div></div>`).join('');
            document.getElementById('radarDirectionSummary').innerText =
                `本次比較 ${totalChecked} 檔主動型 ETF：共辨識 ${goldArray.length} 檔加碼共識股、${warningArray.length} 檔減碼警示股；排名依同方向 ETF 家數，不能單獨視為買賣建議。`;
        }

        function renderSpecialEtfNotice(etfCode) {
            const box = document.getElementById('etfSpecialRiskBanner');
            if (!box) return;
            const cat = getEtfCategory(etfCode);
            if (cat === '槓桿反向') {
                box.style.display = 'block';
                box.innerHTML = `<div class="alert alert-danger border-danger mb-0 shadow-sm">
                    <div class="fw-bold"><i class="bi bi-exclamation-triangle-fill me-2"></i>槓桿／反向型 ETF 風險警示</div>
                    <div class="small mt-1">此類型 ETF 採<b>每日重設槓桿倍數</b>，受複利效應與市場震盪之<b>波動耗損</b>影響，長期報酬可能顯著偏離標的指數倍數表現，不適合長期持有，僅供短期交易或避險參考。</div>
                </div>`;
            } else if (cat === '海外型') {
                box.style.display = 'block';
                box.innerHTML = `<div class="alert alert-info border-info mb-0 shadow-sm">
                    <div class="fw-bold"><i class="bi bi-globe2 me-2"></i>海外型 ETF 折溢價與時差說明</div>
                    <div class="small mt-1">受跨國市場<b>交易時差、海外休市日及匯率波動</b>影響，台股盤中市價與預估淨值常出現時差偏離；評估折溢價時請一併確認淨值來源與海外市場是否開盤。</div>
                </div>`;
            } else if (cat === '債券型') {
                box.style.display = 'block';
                box.innerHTML = `<div class="card border-primary shadow-sm p-3 mb-0">
                    <div class="fw-bold text-primary mb-2"><i class="bi bi-shield-check me-2"></i>債券型 ETF 專屬指標資訊卡</div>
                    <div class="row g-2 text-center small">
                      <div class="col-6 col-md-3"><div class="p-2 bg-light rounded border"><div class="text-muted">有效存續期間</div><div class="fw-bold text-secondary mt-1">無資料</div></div></div>
                      <div class="col-6 col-md-3"><div class="p-2 bg-light rounded border"><div class="text-muted">平均到期殖利率 (YTM)</div><div class="fw-bold text-secondary mt-1">無資料</div></div></div>
                      <div class="col-6 col-md-3"><div class="p-2 bg-light rounded border"><div class="text-muted">信用評等分布</div><div class="fw-bold text-secondary mt-1">無資料</div></div></div>
                      <div class="col-6 col-md-3"><div class="p-2 bg-light rounded border"><div class="text-muted">匯率避險比例</div><div class="fw-bold text-secondary mt-1">無資料</div></div></div>
                    </div>
                    <div class="small text-muted mt-2">註：目前快照尚未串接投信月報債券指標，缺值明確標示為「無資料」。</div>
                </div>`;
            } else if (cat === '期貨型') {
                box.style.display = 'block';
                box.innerHTML = `<div class="alert alert-warning border-warning mb-0 shadow-sm">
                    <div class="fw-bold"><i class="bi bi-lightning-fill me-2"></i>期貨型 ETF 轉倉與波動風險提示</div>
                    <div class="small mt-1">期貨型 ETF 追蹤期貨契約價格，須定期進行契約轉倉，可能產生正逆價差轉倉成本與高波動風險，請留意實質淨值變化。</div>
                </div>`;
            } else {
                box.style.display = 'none';
                box.innerHTML = '';
            }
        }

        function calculateDividendTax() {
            const shares = Math.max(0, toNumber(document.getElementById('calcSharesInput')?.value));
            const divPerShare = Math.max(0, toNumber(document.getElementById('calcDivPerShare')?.value));
            const mode = document.getElementById('calcTaxMode')?.value || 'credit_5';
            const gross = shares * divPerShare;
            // 二代健保補充保費：單次給付達 NT$20,000（含）以上扣繳 2.11%
            const nhi = gross >= 20000 ? Math.round(gross * 0.0211) : 0;
            let incomeTax = 0;
            let taxNote = '未計入所得稅';
            if (mode === 'flat_28') {
                incomeTax = Math.round(gross * 0.28);
                taxNote = '28% 分離課稅';
            } else if (mode.startsWith('credit_')) {
                const rate = Number(mode.split('_')[1] || 0) / 100;
                const credit = Math.min(80000, gross * 0.085);
                incomeTax = Math.round(gross * rate - credit);
                taxNote = `${(rate * 100).toFixed(0)}% 稅率扣除 8.5% 抵減稅額（可抵減/退稅 ${Math.round(credit).toLocaleString()} 元）`;
            }
            const net = Math.round(gross - nhi - incomeTax);
            const netEl = document.getElementById('calcNetResult');
            const detailEl = document.getElementById('calcBreakdownText');
            if (netEl) netEl.innerText = `NT$ ${net.toLocaleString()}`;
            if (detailEl) {
                detailEl.innerHTML = `稅前配息總額：<b>NT$ ${Math.round(gross).toLocaleString()}</b> ｜ 二代健保 (2.11%，單次≥2萬)：<b class="text-danger">-${nhi.toLocaleString()}</b> ｜ 預估所得稅影響 (${taxNote})：<b>${incomeTax >= 0 ? `-${incomeTax.toLocaleString()}` : `+${Math.abs(incomeTax).toLocaleString()} (抵減)`}</b><br><span class="text-muted">※ 本試算<b>僅供估算</b>，未區分收益平準金（免稅）與股利所得比例，實際以投信發放通知書及國稅局為準。</span>`;
            }
        }

        function selectEtf(etfCode) {
            selectedEtf = etfCode;
            document.querySelectorAll('.etf-item-btn').forEach(btn => btn.classList.remove('active'));
            let activeBtn = document.getElementById('btn-etf-' + etfCode);
            if (activeBtn) activeBtn.classList.add('active');

            let mappedName = getEtfName(etfCode);
            renderSpecialEtfNotice(etfCode);
            const geminiEtfBox = document.getElementById('geminiEtfInsight');
            if (geminiEtfBox) {
                geminiEtfBox.innerText = geminiByEtf[etfCode]
                    || (String(etfCode).toUpperCase().endsWith('A')
                        ? '目前沒有此 ETF 的快照分析資料。'
                        : 'Gemini 摘要只針對代號以 A 結尾的 ETF。');
            }
            document.getElementById('txtEtfCode').innerText = etfCode;
            document.getElementById('txtEtfName').innerText = mappedName;
            document.getElementById('etfTitleContainer').style.display = 'block';

            let etfData = globalRawData.filter(d => d.etf === etfCode);
            let dates = [...new Set(etfData.map(d => d.date))].sort((a,b) => new Date(a) - new Date(b));
            if (dates.length === 0) return;

            let latestDate = dates[dates.length - 1];
            document.getElementById('txtUpdateDate').innerText = `(最新資料日期: ${latestDate})`;

            let latestRows = etfData.filter(d => d.date === latestDate);

            let quote = getLiveQuote(etfCode);
            const estimatedNav = getEstimatedNav(etfCode);
            let changePct = quote.changePct === null ? null : quote.changePct.toFixed(2);
            document.getElementById('metaMarketPrice').innerText = quote.price > 0 ? quote.price.toFixed(2) : "無資料";

            // 折溢價資料配對與淨值來源顯性標記
            const discItem = discountMap[etfCode];
            document.getElementById('metaEstimatedNav').innerText = estimatedNav.value > 0 ? estimatedNav.value.toFixed(2) : "無資料";
            document.getElementById('metaEstimatedNav').title = estimatedNav.source;
            const navSourceEl = document.getElementById('metaEstimatedNavSource');
            if (navSourceEl) {
                navSourceEl.innerHTML = `<span class="nav-source-badge ${estimatedNav.badgeClass}" title="${estimatedNav.source}">${estimatedNav.badgeText}</span>`;
            }
            document.getElementById('metaChange').innerText = changePct !== null ? (toNumber(changePct) > 0 ? `+${changePct}%` : `${changePct}%`) : "無資料";
            document.getElementById('metaVolume').innerText = quote.volume > 0 ? `${quote.volume.toLocaleString()} 張` : "無資料";

            // 更新單檔市場綜合卡片 (折溢價、規模、資金流向、三大法人、配息預告)
            const metaDiscEl = document.getElementById('metaEtfDiscount');
            const metaDiscBadgeEl = document.getElementById('metaEtfDiscountBadge');
            if (metaDiscEl && metaDiscBadgeEl) {
                if (discItem) {
                    const diffStr = discItem.diff > 0 ? `+${discItem.diff.toFixed(2)}` : `${discItem.diff.toFixed(2)}`;
                    const ratioStr = discItem.ratio > 0 ? `+${discItem.ratio.toFixed(2)}%` : `${discItem.ratio.toFixed(2)}%`;
                    const rCol = discItem.ratio > 0 ? 'text-danger' : (discItem.ratio < 0 ? 'text-success' : 'text-muted');
                    metaDiscEl.innerHTML = `<span class="${rCol}">${diffStr} (${ratioStr})</span>`;
                    let bClass = 'bg-secondary';
                    if (discItem.status.includes('嚴重溢價')) bClass = 'bg-danger';
                    else if (discItem.status.includes('嚴重折價')) bClass = 'bg-success';
                    else if (discItem.status.includes('溢價')) bClass = 'bg-warning text-dark';
                    else if (discItem.status.includes('折價')) bClass = 'bg-info text-dark';
                    metaDiscBadgeEl.innerHTML = `<span class="badge ${bClass}">${discItem.status}</span> <span class="nav-source-badge nav-src-official">官方/iNAV</span> <span class="text-muted ms-1">${discItem.time || ''}</span>`;
                } else {
                    metaDiscEl.innerText = '無資料';
                    metaDiscBadgeEl.innerText = '無即時折溢價資料';
                }
            }

            const flowItem = sharesFlowMap[etfCode];
            const metaAumEl = document.getElementById('metaEtfAum');
            const metaTotalLotsEl = document.getElementById('metaEtfTotalLots');
            const metaNetFlowEl = document.getElementById('metaEtfNetFlow');
            const metaChangeLotsEl = document.getElementById('metaEtfChangeLots');
            if (metaAumEl) {
                if (flowItem) {
                    metaAumEl.innerText = `${Number(flowItem.aum_billion).toLocaleString()} 億元`;
                    metaTotalLotsEl.innerText = `已發行 ${Number(flowItem.total_lots).toLocaleString()} 張`;
                    const flowVal = Number(flowItem.net_flow_billion || 0);
                    const flowCol = flowVal > 0 ? 'text-danger' : (flowVal < 0 ? 'text-success' : 'text-muted');
                    metaNetFlowEl.innerHTML = `<span class="${flowCol}">${flowVal > 0 ? '+' : ''}${flowVal.toFixed(3)} 億元</span>`;
                    const chgLots = Number(flowItem.change_lots || 0);
                    const chgText = chgLots > 0 ? `申購 +${chgLots.toLocaleString()} 張` : (chgLots < 0 ? `贖回 ${chgLots.toLocaleString()} 張` : '申贖無變動');
                    metaChangeLotsEl.innerText = chgText;
                } else {
                    metaAumEl.innerText = '無資料';
                    metaTotalLotsEl.innerText = '無規模資料';
                    metaNetFlowEl.innerText = '無資料';
                    metaChangeLotsEl.innerText = '無資料';
                }
            }

            const instItem = institutionalMap[etfCode];
            const metaInstEl = document.getElementById('metaEtfInstitutional');
            const metaInstDetailEl = document.getElementById('metaEtfInstDetail');
            if (metaInstEl) {
                if (instItem) {
                    const totLots = Number(instItem.total_lots || 0);
                    const totCol = totLots > 0 ? 'text-danger' : (totLots < 0 ? 'text-success' : 'text-muted');
                    metaInstEl.innerHTML = `<span class="${totCol}">合計 ${totLots > 0 ? '+' : ''}${totLots.toLocaleString()} 張</span>`;
                    metaInstDetailEl.innerHTML = `外資 <b class="${instItem.foreign_lots > 0 ? 'text-danger' : (instItem.foreign_lots < 0 ? 'text-success' : 'text-muted')}">${instItem.foreign_lots > 0 ? '+' : ''}${instItem.foreign_lots.toLocaleString()}</b> | 投信 <b class="${instItem.trust_lots > 0 ? 'text-danger' : (instItem.trust_lots < 0 ? 'text-success' : 'text-muted')}">${instItem.trust_lots > 0 ? '+' : ''}${instItem.trust_lots.toLocaleString()}</b>`;
                } else {
                    metaInstEl.innerText = '無資料';
                    metaInstDetailEl.innerText = '無近期買賣超日報';
                }
            }

            const divEvent = dividendMap[etfCode];
            const perfYieldInfo = getEtfReturnAndYield(etfCode);
            const ttmCashForAlert = perfYieldInfo.ttmDividend || 0;
            const ttmCountForAlert = perfYieldInfo.ttmDividendCount || 0;
            const divAlertEl = document.getElementById('etfDividendAlert');
            if (divAlertEl) {
                const parts = [];
                if (ttmCashForAlert > 0) {
                    const unifiedYield = perfYieldInfo.etfYield || 0;
                    const yStr = unifiedYield > 0
                        ? `｜近一年配息殖利率 <b>${unifiedYield.toFixed(2)}%</b> <span class="text-muted">(公式：近一年累積現金股利 ÷ 最新市價)</span>`
                        : '';
                    parts.push(`<div class="alert alert-info py-2 px-3 small mb-1"><i class="bi bi-cash-coin me-2"></i><b>近一年配息統計：</b>累積現金股利 <b>$${ttmCashForAlert.toFixed(4).replace(/\\.?0+$/, '')}</b> 元（配息 ${ttmCountForAlert} 次）${yStr}</div>`);
                }
                if (divEvent) {
                    parts.push(`<div class="alert alert-warning py-2 px-3 small mb-0"><i class="bi bi-calendar-check-fill me-2"></i><b>除息預告：</b>除息日 <b>${divEvent.ex_date}</b>，每股配息 <b>$${divEvent.cash_dividend_str}</b> 元（最後買進日：<b>${divEvent.last_buy_date}</b>，參考價 $${divEvent.ref_price || '無資料'}）</div>`);
                }
                if (parts.length > 0) {
                    divAlertEl.style.display = 'block';
                    divAlertEl.innerHTML = parts.join('');
                } else {
                    divAlertEl.style.display = 'none';
                }
            }

            // 自動帶入稅後與二代健保試算器的預設每股股利
            const calcDivInput = document.getElementById('calcDivPerShare');
            if (calcDivInput) {
                const suggestedDiv = divEvent && toNumber(divEvent.cash_dividend) > 0
                    ? toNumber(divEvent.cash_dividend)
                    : (ttmCashForAlert > 0 ? ttmCashForAlert : 0);
                if (suggestedDiv > 0) calcDivInput.value = suggestedDiv;
                calculateDividendTax();
            }

            let stocks = latestRows.filter(r => isNormalStock(r.stock, r.name)).sort((a,b) => toNumber(b.weight) - toNumber(a.weight));
            let nonStocks = latestRows.filter(r => !isNormalStock(r.stock, r.name)).sort((a,b) => toNumber(b.weight) - toNumber(a.weight));

            currentEtfStocks = stocks;
            selectedIndustries = [];
            renderStockTable();

            let assetHtml = nonStocks.map(r => `<tr>
                <td class="font-monospace">${r.stock}</td>
                <td>${r.name || r.stock}</td>
                <td class="text-end font-monospace">${toNumber(r.weight).toFixed(2)}%</td>
                <td class="text-end font-monospace">${toNumber(r.volume).toLocaleString()}</td>
            </tr>`).join('');
            document.getElementById('assetTableBody').innerHTML = assetHtml || '<tr><td colspan="4" class="text-center text-muted">無非股票資產項目</td></tr>';

            let totalTwWeightPer = 0, totalTwWeightPbr = 0;
            let weightedPerSum = 0, weightedPbrSum = 0;

            stocks.forEach(r => {
                let perVal = r.per ? Number(r.per) : 0;
                let pbrVal = r.pbr ? Number(r.pbr) : 0;
                let w = Number(r.weight);
                if (perVal > 0) { weightedPerSum += perVal * w; totalTwWeightPer += w; }
                if (pbrVal > 0) { weightedPbrSum += pbrVal * w; totalTwWeightPbr += w; }
            });

            document.getElementById('metaWeightedPer').innerText = totalTwWeightPer > 0 ? (weightedPerSum / totalTwWeightPer).toFixed(2) : "無資料";
            document.getElementById('metaWeightedPbr').innerText = totalTwWeightPbr > 0 ? (weightedPbrSum / totalTwWeightPbr).toFixed(2) : "無資料";
            const top10Weight = stocks.slice(0, 10).reduce((sum, row) => sum + toNumber(row.weight), 0);
            document.getElementById('metaTop10Weight').innerText = `${top10Weight.toFixed(2)}%`;
            document.getElementById('metaHoldingCount').innerText = stocks.length.toLocaleString();

            const previousDate = dates.length > 1 ? dates[dates.length - 2] : null;
            const previousRows = previousDate ? etfData.filter(row => row.date === previousDate && isNormalStock(row.stock, row.name)) : [];
            const currentWeight = stocks.reduce((sum, row) => sum + toNumber(row.weight), 0);
            const previousWeight = previousRows.reduce((sum, row) => sum + toNumber(row.weight), 0);
            const previousMap = new Map(previousRows.map(row => [row.stock, `${row.weight}|${row.volume}`]));
            const changedCount = stocks.filter(row => previousMap.get(row.stock) !== `${row.weight}|${row.volume}`).length
                + previousRows.filter(row => !stocks.some(current => current.stock === row.stock)).length;
            renderIndustryPieChart(stocks);
            refreshEtfChanges(etfCode, dates);
            renderEtfChartStockOptions(etfCode, stocks);
        }

        function renderEtfChartStockOptions(etfCode, stocks) {
            const select = document.getElementById('etfChartStockSelect');
            if (!select) return;
            const previous = select.value;
            const options = stocks
                .filter(row => row.stock)
                .sort((a, b) => toNumber(b.weight) - toNumber(a.weight))
                .map(row => `<option value="${row.stock}">${row.stock} ${row.name || ''}</option>`)
                .join('');
            select.innerHTML = '<option value="">請先選擇個股</option>' + options;
            if (previous && stocks.some(row => row.stock === previous)) select.value = previous;
            else if (stocks.length) select.value = stocks[0].stock;
            renderEtfHoldingChangeChart();
        }

        function renderEtfHoldingChangeChart() {
            const canvas = document.getElementById('etfHoldingChangeChart');
            const select = document.getElementById('etfChartStockSelect');
            if (!canvas || !selectedEtf || !select || !select.value) return;
            const stockCode = select.value;
            const etfRows = globalRawData.filter(row => row.etf === selectedEtf && row.stock === stockCode);
            const etfAllRows = globalRawData.filter(row => row.etf === selectedEtf);
            let dates = [...new Set(etfAllRows.map(row => row.date))].sort((a, b) => new Date(a) - new Date(b));
            const range = document.getElementById('etfChartRangeSelect')?.value || '20';
            if (range !== 'all') dates = dates.slice(-Number(range));

            const byDate = new Map(etfRows.map(row => [row.date, row]));
            const values = [];
            let previousHolding = 0;
            dates.forEach(date => {
                const row = byDate.get(date);
                const holding = row ? toNumber(row.volume) : 0;
                const close = toNumber(priceHistoryData[stockCode]?.[date]);
                const averagePrice = row ? toNumber(row.price) : 0;
                values.push({ date, holding, diff: holding - previousHolding, close, averagePrice });
                previousHolding = holding;
            });

            if (etfHoldingChangeChartInstance) etfHoldingChangeChartInstance.destroy();
            etfHoldingChangeChartInstance = new Chart(canvas.getContext('2d'), {
                data: {
                    labels: values.map(item => item.date),
                    datasets: [
                        { type: 'line', label: '持有股數', data: values.map(item => item.holding), borderColor: '#1e3c72', backgroundColor: 'rgba(30,60,114,0.12)', fill: true, tension: 0.25, yAxisID: 'yHolding', pointRadius: 2 },
                        { type: 'line', label: '收盤價', data: values.map(item => item.close || null), borderColor: '#0e7490', tension: 0.25, yAxisID: 'yPrice', pointRadius: 2 },
                        { type: 'line', label: '平均成交價', data: values.map(item => item.averagePrice || null), borderColor: '#c2410c', borderDash: [5, 4], tension: 0.2, yAxisID: 'yPrice', pointRadius: 1 },
                        { type: 'line', label: '買進', data: values.map(item => item.diff > 0 ? (item.close || item.averagePrice || null) : null), borderColor: '#dc2626', backgroundColor: '#dc2626', showLine: false, pointRadius: 5, yAxisID: 'yPrice' },
                        { type: 'line', label: '賣出', data: values.map(item => item.diff < 0 ? (item.close || item.averagePrice || null) : null), borderColor: '#15803d', backgroundColor: '#15803d', showLine: false, pointRadius: 5, yAxisID: 'yPrice' }
                    ]
                },
                options: {
                    responsive: true, maintainAspectRatio: false,
                    interaction: { mode: 'index', intersect: false },
                    scales: {
                        yHolding: { type: 'linear', position: 'left', title: { display: true, text: '持有股數' }, beginAtZero: true },
                        yPrice: { type: 'linear', position: 'right', title: { display: true, text: '價格' }, grid: { drawOnChartArea: false }, beginAtZero: false }
                    },
                    plugins: { legend: { position: 'top' } }
                }
            });
            const buyCount = values.filter(item => item.diff > 0).length;
            const sellCount = values.filter(item => item.diff < 0).length;
            const flatCount = values.filter(item => item.diff === 0).length;
            const totalDiff = values.reduce((sum, item) => sum + item.diff, 0);
            const direction = totalDiff > 0 ? '區間淨買進' : (totalDiff < 0 ? '區間淨賣出' : '區間持平');
            document.getElementById('etfChartSummary').innerHTML = `<b>${stockCode}</b>：<span class="${totalDiff > 0 ? 'text-danger' : (totalDiff < 0 ? 'text-success' : 'text-secondary')}">${direction} ${totalDiff >= 0 ? '+' : ''}${totalDiff.toLocaleString()} 股</span>；買進 ${buyCount} 日、賣出 ${sellCount} 日、持平 ${flatCount} 日。<br><span class="small text-muted">紅點＝持股增加，綠點＝持股減少；收盤價來自「代號」工作表，缺值時仍保留持股異動。</span>`;
        }

        function renderStockTable() {
            let filtered = currentEtfStocks;
            const query = (document.getElementById('holdingSearchInput')?.value || '').trim().toUpperCase();
            if (selectedIndustries.length > 0) {
                filtered = currentEtfStocks.filter(r => selectedIndustries.includes(r.industry || '未分類'));
            }
            if (query) {
                filtered = filtered.filter(r => `${r.stock} ${r.name || ''}`.toUpperCase().includes(query));
            }

            let container = document.getElementById('selectedIndustryDisplayContainer');
            if (selectedIndustries.length > 0) {
                container.innerHTML = `<span class="badge bg-primary me-2">已篩選產業: ${selectedIndustries.join(', ')}</span><button class="btn btn-sm btn-link text-danger p-0" onclick="clearIndustryFilter()">清除篩選</button>`;
            } else {
                container.innerHTML = '';
            }

            let html = filtered.map(r => {
                let perText = r.per && Number(r.per) > 0 ? Number(r.per).toFixed(2) : "無資料";
                let pbrText = r.pbr && Number(r.pbr) > 0 ? Number(r.pbr).toFixed(2) : "無資料";
                return `<tr>
                    <td class="font-monospace fw-bold">${r.stock}</td>
                    <td class="fw-bold">${r.name || r.stock} <span class="text-muted small">(${r.industry || '未分類'})</span></td>
                    <td class="text-end font-monospace fw-bold text-primary">${toNumber(r.weight).toFixed(2)}%</td>
                    <td class="text-end font-monospace">${toNumber(r.volume).toLocaleString()}</td>
                    <td class="text-end font-monospace">${perText}</td>
                    <td class="text-end font-monospace">${pbrText}</td>
                </tr>`;
            }).join('');
            document.getElementById('stockTableBody').innerHTML = html || '<tr><td colspan="6" class="text-center text-muted">無符合條件之股票明細</td></tr>';
        }

        function clearIndustryFilter() {
            selectedIndustries = [];
            renderStockTable();
        }

        function renderIndustryPieChart(stocks) {
            let industryMap = {};
            stocks.forEach(r => {
                let ind = r.industry || '未分類';
                let w = toNumber(r.weight);
                industryMap[ind] = (industryMap[ind] || 0) + w;
            });

            let labels = Object.keys(industryMap);
            let dataVals = Object.values(industryMap);

            let ctx = document.getElementById('industryPieChart').getContext('2d');
            if (industryChartInstance) {
                industryChartInstance.destroy();
            }

            const bgColors = [
                '#1e3c72', '#2a5298', '#3182ce', '#319795', '#38a169',
                '#d69e2e', '#dd6b20', '#e53e3e', '#805ad5', '#d53f8c',
                '#4a5568', '#718096', '#a0aec0', '#cbd5e0', '#e2e8f0'
            ];

            industryChartInstance = new Chart(ctx, {
                type: 'pie',
                data: {
                    labels: labels,
                    datasets: [{
                        data: dataVals.map(v => parseFloat(v.toFixed(2))),
                        backgroundColor: bgColors.slice(0, labels.length)
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: {
                            position: 'right',
                            labels: {
                                boxWidth: 12,
                                font: { size: 11 },
                                generateLabels: function(chart) {
                                    const dataset = chart.data.datasets[0];
                                    return chart.data.labels.map((label, index) => ({
                                        text: `${label} (${Number(dataset.data[index] || 0).toFixed(2)}%)`,
                                        fillStyle: dataset.backgroundColor[index],
                                        strokeStyle: dataset.backgroundColor[index],
                                        lineWidth: 1,
                                        hidden: !chart.getDataVisibility(index),
                                        index: index
                                    }));
                                }
                            },
                            onClick: function(event, legendItem, legend) {
                                const clickedIndustry = legend.chart.data.labels[legendItem.index];
                                const pos = selectedIndustries.indexOf(clickedIndustry);
                                if (pos > -1) selectedIndustries.splice(pos, 1);
                                else selectedIndustries.push(clickedIndustry);
                                renderStockTable();
                            }
                        },
                        tooltip: {
                            callbacks: {
                                label: function(context) {
                                    return ` ${context.label}: ${context.raw}%`;
                                }
                            }
                        }
                    },
                    onClick: (evt, elements) => {
                        if (elements.length > 0) {
                            let idx = elements[0].index;
                            let clickedIndustry = labels[idx];
                            let pos = selectedIndustries.indexOf(clickedIndustry);
                            if (pos > -1) {
                                selectedIndustries.splice(pos, 1);
                            } else {
                                selectedIndustries.push(clickedIndustry);
                            }
                            renderStockTable();
                        }
                    }
                }
            });
        }

        function renderStockCategoryPieChart(categoryStats) {
            const canvas = document.getElementById('stockCategoryPieChart');
            if (!canvas) return;
            const labels = CATEGORY_ORDER.filter(category => categoryStats[category]?.holding > 0);
            const values = labels.map(category => categoryStats[category].holding);
            if (stockCategoryChartInstance) stockCategoryChartInstance.destroy();
            stockCategoryChartInstance = new Chart(canvas.getContext('2d'), {
                type: 'pie',
                data: {labels, datasets: [{data: values, backgroundColor: ['#c2410c', '#15803d', '#7e22ce', '#1d4ed8', '#0e7490', '#3730a3', '#991b1b', '#854d0e']}]},
                options: {
                    responsive: true, maintainAspectRatio: false,
                    plugins: {legend: {position: 'right', labels: {generateLabels: chart => chart.data.labels.map((label, index) => ({
                        text: `${label} (${Number(chart.data.datasets[0].data[index] || 0).toLocaleString()} 股)`,
                        fillStyle: chart.data.datasets[0].backgroundColor[index], index
                    }))}, onClick: (event, item, legend) => {
                        if (!item || item.index === undefined) return;
                        const clicked = legend.chart.data.labels[item.index];
                        const current = document.getElementById('stockCategoryFilter')?.value || 'all';
                        setStockCategoryFilter(current === clicked ? 'all' : clicked);
                    }}}
                }
            });
        }

        function toggleCustomDates() {
            let type = document.getElementById('rangeType').value;
            document.getElementById('customDateGroup').style.display = (type === 'custom') ? 'block' : 'none';
        }

        function refreshCurrentEtf() {
            if (selectedEtf) {
                let etfData = globalRawData.filter(d => d.etf === selectedEtf);
                let dates = [...new Set(etfData.map(d => d.date))].sort((a,b) => new Date(a) - new Date(b));
                refreshEtfChanges(selectedEtf, dates);
            }
        }

        // =========================================================================
        // 計算經理人連續操作動向輔助函數 (追溯連續加碼/減持天數與累計量)
        // =========================================================================
        function getConsecutiveTrend(etfData, sortedDates, targetDate, sCode, currentDiffVol, unit) {
            let targetIdx = sortedDates.indexOf(targetDate);
            if (targetIdx <= 0) {
                if (currentDiffVol > 0) return { days: 1, vol: currentDiffVol, type: 'buy' };
                if (currentDiffVol < 0) return { days: 1, vol: currentDiffVol, type: 'sell' };
                return { days: 0, vol: 0, type: 'flat' };
            }

            let dailyVols = [];
            for (let i = 0; i <= targetIdx; i++) {
                let d = sortedDates[i];
                let row = etfData.find(x => x.date === d && x.stock === sCode);
                dailyVols.push(row ? toNumber(row.volume) : 0);
            }

            let diffs = [];
            for (let i = 1; i < dailyVols.length; i++) {
                diffs.push(dailyVols[i] - dailyVols[i-1]);
            }

            if (diffs.length === 0) {
                return { days: 1, vol: currentDiffVol, type: currentDiffVol >= 0 ? 'buy' : 'sell' };
            }

            let lastDiff = diffs[diffs.length - 1];
            if (lastDiff === 0) {
                if (currentDiffVol > 0) lastDiff = currentDiffVol;
                else if (currentDiffVol < 0) lastDiff = currentDiffVol;
                else return { days: 0, vol: 0, type: 'flat' };
            }

            let isBuy = lastDiff > 0;
            let days = 0;
            let sumVol = 0;

            for (let i = diffs.length - 1; i >= 0; i--) {
                let diff = diffs[i];
                if (isBuy && diff > 0) {
                    days++;
                    sumVol += diff;
                } else if (!isBuy && diff < 0) {
                    days++;
                    sumVol += diff;
                } else {
                    break;
                }
            }

            return {
                days: days,
                vol: sumVol,
                type: isBuy ? 'buy' : 'sell'
            };
        }

        // =========================================================================
        // 修正成分股經理人籌碼異動明細（依照 新增 -> 加碼 -> 減持 -> 剔除 排序）
        // =========================================================================
        function refreshEtfChanges(etfCode, sortedDates) {
            if (!sortedDates || sortedDates.length < 2) {
                document.getElementById('changeTableBody').innerHTML = '<tr><td colspan="4" class="text-center text-muted py-3">目前沒有足夠的兩個交易日可比較</td></tr>';
                return;
            }
            let type = document.getElementById('rangeType').value;
            let dOld = null, dNew = sortedDates[sortedDates.length - 1];

            if (type === 'custom') {
                dOld = document.getElementById('startDateInput').value;
                dNew = document.getElementById('endDateInput').value;
            } else {
                let offset = parseInt(type);
                if (sortedDates.length > offset) {
                    dOld = sortedDates[sortedDates.length - 1 - offset];
                } else {
                    dOld = sortedDates[0];
                }
            }

            if (!dOld || !dNew || dOld === dNew) {
                document.getElementById('changeTableBody').innerHTML = '<tr><td colspan="4" class="text-center text-muted py-3">請選擇兩個不同的資料日期</td></tr>';
                return;
            }

            let etfData = globalRawData.filter(d => d.etf === etfCode);
            let oldRows = etfData.filter(d => d.date === dOld);
            let newRows = etfData.filter(d => d.date === dNew);

            let allStocks = [...new Set([...oldRows.map(r=>r.stock), ...newRows.map(r=>r.stock)])];

            let changes = [];
            allStocks.forEach(sCode => {
                let oRow = oldRows.find(x => x.stock === sCode);
                let nRow = newRows.find(x => x.stock === sCode);
                let sName = nRow ? nRow.name : (oRow ? oRow.name : sCode);

                if (!isNormalStock(sCode, sName)) return;

                let oVol = oRow ? toNumber(oRow.volume) : 0;
                let nVol = nRow ? toNumber(nRow.volume) : 0;
                let diffVol = nVol - oVol;

                let oW = oRow ? toNumber(oRow.weight) : 0;
                let nW = nRow ? toNumber(nRow.weight) : 0;
                let diffW = nW - oW;

                let natureOrder = 0;
                let natureBadge = "";

                if (oVol === 0 && nVol > 0) {
                    natureOrder = 1; // 1. 新增
                    natureBadge = `<span class="badge-nature-new"><i class="bi bi-plus-lg me-1"></i>新增</span>`;
                } else if (oVol > 0 && nVol > oVol) {
                    natureOrder = 2; // 2. 加碼/增加
                    natureBadge = `<span class="badge-nature-up"><i class="bi bi-arrow-up-right me-1"></i>加碼</span>`;
                } else if (nVol > 0 && nVol < oVol) {
                    natureOrder = 3; // 3. 減持
                    natureBadge = `<span class="badge-nature-down"><i class="bi bi-arrow-down-right me-1"></i>減持</span>`;
                } else if (oVol > 0 && nVol === 0) {
                    natureOrder = 4; // 4. 剔除/刪除
                    natureBadge = `<span class="badge-nature-delete"><i class="bi bi-trash3-fill me-1"></i>剔除</span>`;
                } else {
                    return; // 無變動不列入
                }

                let isDom = /^\\d{4,6}$/.test(sCode.trim());
                let unit = isDom ? "股" : "股";

                // 計算經理人連續操作動向
                let trendInfo = getConsecutiveTrend(etfData, sortedDates, dNew, sCode, diffVol, unit);

                changes.push({
                    code: sCode,
                    name: sName,
                    natureOrder: natureOrder,
                    natureBadge: natureBadge,
                    diffVol: diffVol,
                    diffW: diffW,
                    unit: unit,
                    absVol: Math.abs(diffVol),
                    trendInfo: trendInfo
                });
            });

            // 核心排序：1. 新增 -> 2. 加碼 -> 3. 減持 -> 4. 剔除
            // 同類別內依據變動股數 (absVol) 從大到小排列
            changes.sort((a, b) => {
                if (a.natureOrder !== b.natureOrder) {
                    return a.natureOrder - b.natureOrder;
                }
                return b.absVol - a.absVol;
            });

            let html = changes.map(item => {
                let volClass = item.diffVol > 0 ? "text-danger" : "text-success";
                let sign = item.diffVol > 0 ? "+" : "";
                let wSign = item.diffW > 0 ? "+" : "";

                let trendBadge = "";
                let t = item.trendInfo;

                if (t.type === 'buy') {
                    if (t.days > 1) {
                        trendBadge = `<span class="badge-trend-buy"><i class="bi bi-graph-up-arrow me-1"></i>連買 ${t.days} 天 (+${t.vol.toLocaleString()} ${item.unit})</span>`;
                    } else if (item.natureOrder === 1) {
                        trendBadge = `<span class="badge-nature-new-pill"><i class="bi bi-plus-circle-fill me-1"></i>首日建倉 (+${item.diffVol.toLocaleString()} ${item.unit})</span>`;
                    } else {
                        trendBadge = `<span class="badge-trend-buy"><i class="bi bi-cart-plus-fill me-1"></i>加碼買進 1 天 (+${t.vol.toLocaleString()} ${item.unit})</span>`;
                    }
                } else if (t.type === 'sell') {
                    if (t.days > 1 && item.natureOrder === 4) {
                        trendBadge = `<span class="badge-trend-sell"><i class="bi bi-graph-down-arrow me-1"></i>連賣 ${t.days} 天 (累積清倉)</span>`;
                    } else if (t.days > 1) {
                        trendBadge = `<span class="badge-trend-sell"><i class="bi bi-graph-down-arrow me-1"></i>連賣 ${t.days} 天 (${t.vol.toLocaleString()} ${item.unit})</span>`;
                    } else if (item.natureOrder === 4) {
                        trendBadge = `<span class="badge-nature-delete-pill"><i class="bi bi-dash-circle-fill me-1"></i>單日清倉剔除 (${item.diffVol.toLocaleString()} ${item.unit})</span>`;
                    } else {
                        trendBadge = `<span class="badge-trend-sell"><i class="bi bi-cart-dash-fill me-1"></i>減持賣出 1 天 (${t.vol.toLocaleString()} ${item.unit})</span>`;
                    }
                } else {
                    trendBadge = `<span class="badge bg-light text-secondary border"><i class="bi bi-dash me-1"></i>無顯著連續動向</span>`;
                }

                return `<tr>
                    <td class="fw-bold font-monospace fs-6">${item.code} <span class="text-secondary small ms-1 fw-normal">${item.name}</span></td>
                    <td>${item.natureBadge}</td>
                    <td class="text-end font-monospace fw-bold ${volClass} fs-6">${sign}${item.diffVol.toLocaleString()} ${item.unit} <span class="small text-muted fw-normal">(${wSign}${item.diffW.toFixed(2)}%)</span></td>
                    <td class="px-4">${trendBadge}</td>
                </tr>`;
            }).join('');

            document.getElementById('changeTableBody').innerHTML = html || '<tr><td colspan="4" class="text-center text-muted py-3">此雙日期區間內無成分股異動數據</td></tr>';

            runManagerStyleDiagnosis(etfCode, dOld, dNew, sortedDates);
        }

        function runManagerStyleDiagnosis(etfName, dOld, dNew, sortedDates) {
            let etfData = globalRawData.filter(d => d.etf === etfName);
            let oldRows = etfData.filter(d => d.date === dOld);
            let newRows = etfData.filter(d => d.date === dNew);

            if (oldRows.length === 0 || newRows.length === 0) return;

            let allStockTokens = [...new Set([...oldRows.map(r=>r.stock), ...newRows.map(r=>r.stock)])];
            let absWeightDiffSum = 0;

            // 以固定期初價格重新評估前後兩期持股，排除期間價格漲跌造成的權重自然漂移
            let totalOldConstVal = 0;
            let totalNewConstVal = 0;
            const stockPairs = [];

            allStockTokens.forEach(s => {
                let oRow = oldRows.find(x => x.stock === s);
                let nRow = newRows.find(x => x.stock === s);
                let oW = oRow ? Number(oRow.weight) : 0;
                let nW = nRow ? Number(nRow.weight) : 0;
                absWeightDiffSum += Math.abs(nW - oW);

                let oVol = oRow ? toNumber(oRow.volume) : 0;
                let nVol = nRow ? toNumber(nRow.volume) : 0;
                let pBase = (oRow && toNumber(oRow.price) > 0) ? toNumber(oRow.price)
                    : (toNumber(priceHistoryData[s]?.[dOld]) > 0 ? toNumber(priceHistoryData[s]?.[dOld])
                    : ((nRow && toNumber(nRow.price) > 0) ? toNumber(nRow.price)
                    : toNumber(priceHistoryData[s]?.[dNew])));

                if (pBase > 0 && (oVol > 0 || nVol > 0)) {
                    totalOldConstVal += oVol * pBase;
                    totalNewConstVal += nVol * pBase;
                    stockPairs.push({ oVol, nVol, pBase });
                }
            });

            let rawTurnoverRate = absWeightDiffSum / 2;
            let turnoverRate = rawTurnoverRate;
            let driftExcluded = false;
            if (totalOldConstVal > 0 && totalNewConstVal > 0) {
                let activeDiffSum = 0;
                stockPairs.forEach(item => {
                    const wOldConst = (item.oVol * item.pBase) / totalOldConstVal * 100;
                    const wNewConst = (item.nVol * item.pBase) / totalNewConstVal * 100;
                    activeDiffSum += Math.abs(wNewConst - wOldConst);
                });
                turnoverRate = activeDiffSum / 2;
                driftExcluded = true;
            }

            document.getElementById('txtTurnoverRate').innerText = turnoverRate.toFixed(2) + "%";
            const rawNoteEl = document.getElementById('txtRawTurnoverNote');
            if (rawNoteEl) {
                rawNoteEl.innerText = driftExcluded
                    ? `未排除漂移原始權重變動：${rawTurnoverRate.toFixed(2)}%`
                    : '價格資料不足，暫以原始權重變動計算';
            }
            document.getElementById('txtDiagnosticInterval').innerText = `${dOld} 至 ${dNew}`;

            let styleTagText = "", styleTagClass = "";
            if (turnoverRate < 5) {
                styleTagText = "超低頻價值長抱流派 (周轉率 < 5%)";
                styleTagClass = "bg-success";
            } else if (turnoverRate < 15) {
                styleTagText = "穩健長期價值投資 (周轉率 5%~15%)";
                styleTagClass = "bg-success-subtle text-success border border-success";
            } else if (turnoverRate <= 35) {
                styleTagText = "動態靈活戰術調整 (周轉率 15%~35%)";
                styleTagClass = "bg-primary";
            } else {
                styleTagText = "積極高周轉波段流派 (周轉率 > 35%)";
                styleTagClass = "bg-danger";
            }

            let badge = document.getElementById('badgeStyleTag');
            badge.innerText = styleTagText;
            badge.className = "badge " + styleTagClass + " fs-6 px-3 py-2";

            let latestStocks = newRows.filter(r => isNormalStock(r.stock, r.name)).sort((a,b) => b.weight - a.weight);
            let totalObservedDays = sortedDates.length;
            let occurrenceMap = {};

            sortedDates.forEach(d => {
                let dayRows = etfData.filter(x => x.date === d);
                dayRows.forEach(r => {
                    if (r.stock && isNormalStock(r.stock, r.name)) {
                        occurrenceMap[r.stock] = (occurrenceMap[r.stock] || 0) + 1;
                    }
                });
            });

            let coreHtml = "", satelliteHtml = "";
            let allHistoricalStocks = Object.keys(occurrenceMap);

            allHistoricalStocks.forEach(sCode => {
                let appearanceRate = occurrenceMap[sCode] / totalObservedDays;
                let lRow = latestStocks.find(x => x.stock === sCode);
                let currentWeight = lRow ? Number(lRow.weight) : 0;
                let sName = lRow ? lRow.name : (etfData.find(x => x.stock === sCode)?.name || "歷史成分股");

                if (currentWeight >= 4 && appearanceRate >= 0.8) {
                    coreHtml += `<span class="badge bg-danger text-white m-1 p-2"><b>${sCode}</b> ${sName} (${currentWeight.toFixed(1)}%)</span>`;
                } else if (currentWeight < 2 && appearanceRate < 0.4 && currentWeight > 0) {
                    satelliteHtml += `<span class="badge bg-info text-dark m-1 p-2"><b>${sCode}</b> ${sName} (${currentWeight.toFixed(1)}%)</span>`;
                }
            });

            document.getElementById('boxCoreList').innerHTML = coreHtml || '<span class="text-muted small p-2">無符合核心高權重長持股條件標的</span>';
            document.getElementById('boxSatelliteList').innerHTML = satelliteHtml || '<span class="text-muted small p-2">無符合低權重短線衛星股條件標的</span>';

            document.getElementById('diagResultTextContainer').innerHTML = '<p class="text-muted mb-0"><i class="bi bi-lightbulb me-1"></i>經理人調倉趨勢：已完成排除價格漂移之主動換股率計算。</p>';
            document.getElementById('diagnosticCard').style.display = 'block';
        }

        function searchStockSuggestions(query, targetBoxId, inputId, isMatcher) {
            let box = document.getElementById(targetBoxId);
            if (!query || query.trim() === '') {
                box.style.display = 'none';
                return;
            }

            let q = query.trim().toUpperCase();
            let matches = [];
            let seen = new Set();

            Object.keys(tickerMappingData).forEach(code => {
                let name = tickerMappingData[code].name || '';
                if (code.toUpperCase().includes(q) || name.toUpperCase().includes(q)) {
                    const identity = tickerMappingData[code].security_key || getSecurityIdentityKey(code);
                    if (!seen.has(identity)) {
                        seen.add(identity);
                        matches.push({ code: code, name: name, identity: identity });
                    }
                }
            });

            globalRawData.forEach(r => {
                if (r.stock && isNormalStock(r.stock, r.name)) {
                    let code = r.stock;
                    let name = r.name || '';
                    if (code.toUpperCase().includes(q) || name.toUpperCase().includes(q)) {
                        const identity = getRowSecurityKey(r);
                        if (!seen.has(identity)) {
                            seen.add(identity);
                            matches.push({ code: code, name: name, identity: identity });
                        }
                    }
                }
            });

            matches = matches.slice(0, 10);
            if (matches.length === 0) {
                box.style.display = 'none';
                return;
            }

            let html = matches.map(m => `
                <div class="suggestion-item" onclick="selectStockSuggestion('${m.code}', '${m.name}', '${inputId}', '${targetBoxId}', ${isMatcher})">
                    <b>${m.code}</b> <span class="text-muted ms-2">${m.name}</span>
                </div>
            `).join('');

            box.innerHTML = html;
            box.style.display = 'block';
        }

        function selectStockSuggestion(code, name, inputId, targetBoxId, isMatcher) {
            document.getElementById(targetBoxId).style.display = 'none';
            if (isMatcher) {
                document.getElementById(inputId).value = '';
                addTargetStock(code, name);
            } else {
                document.getElementById(inputId).value = code;
                searchStockDistribution();
            }
        }

        function searchStockDistribution() {
            let sCode = document.getElementById('stockSearchInput').value.trim();
            if (!sCode) return;

            const searchIdentity = getSecurityIdentityKey(sCode);
            const upperSearch = sCode.toUpperCase();
            let stockRows = stockRowsByIdentity[searchIdentity] || [];
            if (stockRows.length === 0) {
                stockRows = globalRawData.filter(d =>
                    d.stock.toUpperCase() === upperSearch
                    || (d.name && d.name.toUpperCase().includes(upperSearch))
                );
            }
            const externalSignal = stockRows.length === 0
                ? [...(institutionalRaw?.data || []), ...(dividendCalendarRaw?.events || [])].find(item =>
                    String(item.code || '').toUpperCase() === sCode.toUpperCase()
                    || (item.name && String(item.name).toUpperCase().includes(sCode.toUpperCase()))
                )
                : null;
            if (stockRows.length === 0 && !externalSignal) {
                alert("在大數據資料庫中找不到該個股紀錄。");
                return;
            }

            let targetCode = stockRows[0]?.stock || externalSignal.code;
            let targetName = stockRows.find(row => row.name)?.name
                || tickerMappingData[targetCode]?.name
                || externalSignal?.name
                || targetCode;

            document.getElementById('resStockTitle').innerText = `${targetCode} ${targetName}`;
            document.getElementById('stockResultContainer').style.display = 'block';
            const externalNotice = document.getElementById('stockExternalDataNotice');
            if (externalNotice) externalNotice.style.display = stockRows.length === 0 ? 'block' : 'none';

            // 更新個股的三大法人買賣超動態 (TWSE T86)
            const stockInst = institutionalMap[targetCode];
            const selectedInstRange = parseInt(document.getElementById('stockChangeRange')?.value || '1');
            // 法人爬蟲若提供 history/daily/records，依個股頁所選區間加總；只有單日資料時仍顯示當日值。
            const flattenInstHistory = (source) => {
                if (Array.isArray(source)) return source;
                if (!source || typeof source !== 'object') return [];
                return Object.entries(source).flatMap(([date, rows]) => (Array.isArray(rows) ? rows : []).map(item => ({ ...item, date: item.date || date })));
            };
            const instHistory = [
                ...(Array.isArray(institutionalRaw?.data) ? institutionalRaw.data.filter(item => String(item.code || '') === String(targetCode) && item.date) : []),
                ...flattenInstHistory(institutionalRaw?.history),
                ...flattenInstHistory(institutionalRaw?.daily),
                ...flattenInstHistory(institutionalRaw?.records)
            ].filter(item => String(item.code || '') === String(targetCode));
            const instRows = instHistory.length ? instHistory : (stockInst ? [stockInst] : []);
            const instDates = [...new Set(instRows.map(item => item.date).filter(Boolean))].sort((a,b) => new Date(a) - new Date(b));
            const rangeInstRows = instDates.length > selectedInstRange
                ? instRows.filter(item => instDates.slice(-selectedInstRange).includes(item.date))
                : instRows;
            const stockInstRange = rangeInstRows.length ? {
                date: instDates.length > 1 ? `${instDates[Math.max(0, instDates.length - selectedInstRange)]} ~ ${instDates[instDates.length - 1]}` : stockInst?.date,
                foreign_lots: rangeInstRows.reduce((sum, item) => sum + instLots(item, 'foreign'), 0),
                trust_lots: rangeInstRows.reduce((sum, item) => sum + instLots(item, 'trust'), 0),
                dealer_lots: rangeInstRows.reduce((sum, item) => sum + instLots(item, 'dealer'), 0),
                total_lots: rangeInstRows.reduce((sum, item) => sum + instLots(item, 'total'), 0)
            } : null;
            const stockDiv = dividendMap[targetCode];
            const stockInstCard = document.getElementById('stockInstitutionalCard');
            if (stockInstCard) {
                if (stockInstRange) {
                    stockInstCard.style.display = 'block';
                    document.getElementById('stockInstDate').innerText = stockInstRange.date ? `區間：${stockInstRange.date}` : '';
                    const fmtLot = (n) => {
                        const num = Number(n || 0);
                        const color = num > 0 ? 'text-danger' : (num < 0 ? 'text-success' : 'text-muted');
                        return `<span class="${color}">${num > 0 ? '+' : ''}${num.toLocaleString()} 張</span>`;
                    };
                    document.getElementById('stockForeignLots').innerHTML = fmtLot(stockInstRange.foreign_lots);
                    document.getElementById('stockTrustLots').innerHTML = fmtLot(stockInstRange.trust_lots);
                    document.getElementById('stockDealerLots').innerHTML = fmtLot(stockInstRange.dealer_lots);
                    document.getElementById('stockTotalLots').innerHTML = fmtLot(stockInstRange.total_lots);
                } else {
                    document.getElementById('stockInstDate').innerText = '';
                    ['stockForeignLots', 'stockTrustLots', 'stockDealerLots', 'stockTotalLots']
                        .forEach(id => { document.getElementById(id).innerText = '無資料'; });
                }
                stockInstCard.style.display = stockInstRange || stockDiv ? 'block' : 'none';
            }

            // 更新個股除權息預告
            const stockDivAlert = document.getElementById('stockDividendAlert');
            if (stockDivAlert) {
                if (stockDiv) {
                    stockDivAlert.style.display = 'block';
                    stockDivAlert.innerHTML = `<div class="alert alert-warning py-2 px-3 small mb-0"><i class="bi bi-calendar-event me-2"></i><b>除權息預告：</b>除息日 <b>${stockDiv.ex_date}</b>，每股現金股利 <b>$${stockDiv.cash_dividend_str}</b> 元（最後買進日：<b>${stockDiv.last_buy_date}</b>，參考價 $${stockDiv.ref_price || '無資料'}）</div>`;
                } else {
                    stockDivAlert.style.display = 'none';
                }
            }

            let etfSet = sortEtfCodes([...new Set(globalRawData.map(d => d.etf))]);
            let latestHolders = [];
            let changedHolders = [];
            let totalVolDiff = 0;
            let totalHoldingVol = 0;
            const stockCategoryStats = {};
            CATEGORY_ORDER.forEach(category => {
                stockCategoryStats[category] = { holding: 0, diff: 0, etfs: 0 };
            });

            etfSet.forEach(eCode => {
                let eData = etfRowsByEtf[eCode] || [];
                let dates = etfDatesByEtf[eCode] || [];
                if (dates.length === 0) return;

                let latestDate = dates[dates.length - 1];
                let lRow = eData.find(d => d.date === latestDate && getRowSecurityKey(d) === searchIdentity);
                const rangeOffset = parseInt(document.getElementById('stockChangeRange')?.value || '1');
                const oldIndex = dates.length - 1 - rangeOffset;
                let oRow = oldIndex >= 0
                    ? eData.find(d => d.date === dates[oldIndex] && getRowSecurityKey(d) === searchIdentity)
                    : null;
                let oVol = oRow ? toNumber(oRow.volume) : 0;
                let nVol = lRow ? toNumber(lRow.volume) : 0;
                let diffVol = oldIndex >= 0 ? nVol - oVol : 0;
                totalHoldingVol += nVol;
                const stockCategory = getEtfCategory(eCode);
                if (stockCategoryStats[stockCategory]) {
                    stockCategoryStats[stockCategory].holding += nVol;
                    stockCategoryStats[stockCategory].diff += oldIndex >= 0 ? diffVol : 0;
                    if (lRow) stockCategoryStats[stockCategory].etfs += 1;
                }

                if (lRow) {
                    latestHolders.push({
                        etf: eCode,
                        etfName: getEtfName(eCode),
                        etfCategory: getEtfCategory(eCode),
                        weight: toNumber(lRow.weight),
                        volume: nVol
                    });
                }

                if (oldIndex >= 0) {
                    totalVolDiff += diffVol;
                }

                // 左側只顯示有異動的 ETF；沒有變動的基金不列入。
                if (diffVol !== 0) {
                    let changeType = diffVol > 0 ? "加碼" : "減持";
                    let badgeClass = diffVol > 0 ? "badge-trend-buy" : "badge-trend-sell";
                    if (oVol === 0 && nVol > 0) {
                        changeType = "新增";
                        badgeClass = "badge-nature-new-pill";
                    } else if (oVol > 0 && nVol === 0) {
                        changeType = "剔除";
                        badgeClass = "badge-nature-delete-pill";
                    }
                    changedHolders.push({
                        etf: eCode,
                        etfName: getEtfName(eCode),
                        etfCategory: getEtfCategory(eCode),
                        diffVol: diffVol,
                        changeType: changeType,
                        natureOrder: changeType === "新增" ? 1 : (changeType === "加碼" ? 2 : (changeType === "減持" ? 3 : 4)),
                        badgeClass: badgeClass
                    });
                }
            });

            latestHolders.sort((a,b) => b.weight - a.weight);
            changedHolders.sort((a, b) => a.natureOrder - b.natureOrder || Math.abs(b.diffVol) - Math.abs(a.diffVol));

            document.getElementById('stockCategorySummary').innerHTML = CATEGORY_ORDER.map(category => {
                const item = stockCategoryStats[category];
                const diffText = item.diff > 0 ? `+${item.diff.toLocaleString()}` : item.diff.toLocaleString();
                const diffClass = item.diff > 0 ? 'text-danger' : (item.diff < 0 ? 'text-success' : 'text-muted');
                return `<div class="col-6 col-xl-3" data-category="${category}"><div class="card p-3 h-100">
                    <div class="d-flex justify-content-between align-items-center">${categoryBadgeHtml(category)}<span class="small text-muted">${item.etfs} 檔持有</span></div>
                    <div class="small text-muted mt-2">分類合計持有：<b>${item.holding.toLocaleString()}</b></div>
                    <div class="small text-muted">所選區間變化：<b class="${diffClass}">${diffText}</b></div>
                </div></div>`;
            }).join('');
            const insightEl = document.getElementById('stockInsightCards');
            if (insightEl) {
                const top3Weight = latestHolders.slice().sort((a, b) => b.weight - a.weight).slice(0, 3).reduce((sum, row) => sum + row.weight, 0);
                const etfDirection = totalVolDiff > 0 ? 'ETF 整體加碼' : (totalVolDiff < 0 ? 'ETF 整體減碼' : 'ETF 整體持平');
                const instDirection = stockInstRange ? (stockInstRange.total_lots > 0 ? '法人整體買超' : (stockInstRange.total_lots < 0 ? '法人整體賣超' : '法人整體持平')) : '法人資料不足';
                const agreement = stockInstRange && totalVolDiff !== 0 && stockInstRange.total_lots !== 0
                    ? ((totalVolDiff > 0) === (stockInstRange.total_lots > 0) ? '方向一致' : '方向分歧') : '無法判定';
                insightEl.innerHTML = [
                    ['ETF 持股集中度', `${latestHolders.length} 檔 ETF 持有`, `前 3 大合計 ${top3Weight.toFixed(2)}%`, 'text-primary'],
                    ['ETF／法人方向一致性', agreement, `${etfDirection}｜${instDirection}`, agreement === '方向一致' ? 'text-success' : 'text-warning']
                ].map(item => `<div class="col-md-6"><div class="meta-card h-100"><div class="meta-label">${item[0]}</div><div class="meta-value ${item[3]}">${item[1]}</div><div class="small text-muted mt-1">${item[2]}</div></div></div>`).join('');
            }
            renderStockCategoryPieChart(stockCategoryStats);

            let totalVolStr = totalVolDiff > 0 ? `+${totalVolDiff.toLocaleString()} 股` : `${totalVolDiff.toLocaleString()} 股`;
            document.getElementById('trendStockTotalVol').innerText = totalVolStr;
            document.getElementById('trendStockTotalHolding').innerText = `${totalHoldingVol.toLocaleString()} 股`;
            document.getElementById('trendStockStatus').innerText = totalVolDiff > 0 ? "淨買超加碼" : (totalVolDiff < 0 ? "淨賣超減持" : "持平");

            let distHtml = changedHolders.map(h => `<tr data-category="${h.etfCategory}">
                <td class="fw-bold font-monospace">${h.etf} <span class="text-muted small ms-1">${h.etfName}</span> ${categoryBadgeHtml(h.etfCategory)}</td>
                <td class="text-end font-monospace ${h.diffVol > 0 ? 'text-danger' : 'text-success'}">
                    <span class="${h.badgeClass}">${h.changeType}</span>
                    ${h.diffVol > 0 ? '+' : ''}${h.diffVol.toLocaleString()} 股
                </td>
            </tr>`).join('');
            document.getElementById('stockDistBody').innerHTML = distHtml || '<tr><td colspan="2" class="text-center text-muted">最近區間沒有 ETF 籌碼異動</td></tr>';

            let distHtml2 = latestHolders.map(h => `<tr data-category="${h.etfCategory}">
                <td class="fw-bold font-monospace text-primary">${h.etf}</td>
                <td class="fw-bold text-secondary">${h.etfName} ${categoryBadgeHtml(h.etfCategory)}</td>
                <td class="text-end font-monospace fw-bold text-primary">${h.weight.toFixed(2)}%</td>
                <td class="text-end font-monospace">${h.volume.toLocaleString()}</td>
            </tr>`).join('');
            document.getElementById('stockDistBody2').innerHTML = distHtml2 || '<tr><td colspan="4" class="text-center text-muted">無持有數據</td></tr>';
            filterStockDistributionByCategory();
        }

        function addTargetStock(code, name) {
            const identity = getSecurityIdentityKey(code);
            if (selectedTargetStocks.some(s => s.identity === identity)) return;
            selectedTargetStocks.push({ code: code, name: name, identity: identity });
            renderTargetStockTags();
            calculateStockMatcher();
        }

        function removeTargetStock(code) {
            const identity = getSecurityIdentityKey(code);
            selectedTargetStocks = selectedTargetStocks.filter(s => s.identity !== identity);
            renderTargetStockTags();
            calculateStockMatcher();
        }

        function renderTargetStockTags() {
            let container = document.getElementById('selectedTargetContainer');
            if (selectedTargetStocks.length === 0) {
                container.innerHTML = '<span class="text-muted small py-1" id="noTargetText">尚未選取任何公司，請從上方搜尋框輸入並挑選組合</span>';
                return;
            }

            let html = selectedTargetStocks.map(s => `
                <span class="selected-stock-tag">
                    <b>${s.code}</b> ${s.name}
                    <i class="bi bi-x-circle-fill" onclick="removeTargetStock('${s.code}')"></i>
                </span>
            `).join('');
            container.innerHTML = html;
        }

        function calculateStockMatcher() {
            if (selectedTargetStocks.length === 0) {
                document.getElementById('matchResultBody').innerHTML = '<tr><td colspan="5" class="text-center py-4 text-muted">請先在上方搜尋並點選加入欲觀測的個股目標組合。</td></tr>';
                return;
            }

            let etfSet = sortEtfCodes([...new Set(globalRawData.map(d => d.etf))]);
            let results = [];

            etfSet.forEach(eCode => {
                let eData = etfRowsByEtf[eCode] || [];
                let dates = etfDatesByEtf[eCode] || [];
                if (dates.length === 0) return;

                let latestDate = dates[dates.length - 1];
                let latestRows = eData.filter(d => d.date === latestDate);

                let matchedHoldings = [];
                let totalMatchWeight = 0;

                selectedTargetStocks.forEach(target => {
                    let match = latestRows.find(r => getRowSecurityKey(r) === target.identity);
                    if (match) {
                        let w = toNumber(match.weight);
                        totalMatchWeight += w;
                        matchedHoldings.push({ code: target.code, name: target.name, weight: w });
                    }
                });

                if (matchedHoldings.length > 0) {
                    results.push({
                        etf: eCode,
                        etfName: getEtfName(eCode),
                        totalWeight: totalMatchWeight,
                        matchedCount: matchedHoldings.length,
                        matchedHoldings: matchedHoldings
                    });
                }
            });

            // 先按涵蓋檔數排序，再按涵蓋目標的總權重排序；例如三檔目標會優先顯示三檔皆有的 ETF。
            results.sort((a,b) => b.matchedCount - a.matchedCount || b.totalWeight - a.totalWeight || a.etf.localeCompare(b.etf));

            let html = results.map(r => {
                let detailChips = r.matchedHoldings.map(h => `<span class="badge bg-light text-primary border me-1"><b>${h.code}</b> ${h.name} (${h.weight.toFixed(2)}%)</span>`).join('');
                return `<tr>
                    <td class="fw-bold font-monospace text-primary fs-6">${r.etf}</td>
                    <td class="fw-bold text-secondary">${r.etfName}</td>
                    <td class="text-center"><span class="badge ${r.matchedCount === selectedTargetStocks.length ? 'bg-success' : 'bg-light text-secondary border'}">${r.matchedCount} / ${selectedTargetStocks.length} 檔</span></td>
                    <td class="text-end font-monospace fw-bold text-danger fs-6">${r.totalWeight.toFixed(2)}%</td>
                    <td class="px-4">${detailChips}</td>
                </tr>`;
            }).join('');

            document.getElementById('matchResultBody').innerHTML = html || '<tr><td colspan="5" class="text-center py-4 text-muted">全市場 ETF 中尚無同時包含您選取目標之組合。</td></tr>';
        }

        function toggleGlobalChanges() {
            let type = document.getElementById('globalRangeType').value;
            document.getElementById('globalCustomDateGroup').style.display = (type === 'custom') ? 'block' : 'none';
            const labels = { '1': '最新交易日與前一交易日', '5': '最新交易日與約五個交易日前', '20': '最新交易日與約一個月前' };
            const hint = document.getElementById('globalRangeHint');
            if (hint) hint.innerHTML = `<i class="bi bi-info-circle me-1"></i>將比較${labels[type] || '指定日期'}；本頁僅統計主動型 ETF 的新增／剔除成分股。`;
        }

        function loadGlobalChanges() {
            let type = document.getElementById('globalRangeType').value;
            let dates = [...new Set(globalRawData.map(d => d.date))].sort((a,b) => new Date(a) - new Date(b));
            if (dates.length < 2) return;

            let dOld = null, dNew = dates[dates.length - 1];
            if (type === 'custom') {
                dOld = document.getElementById('globalStartDate').value;
                dNew = document.getElementById('globalEndDate').value;
            } else {
                let offset = parseInt(type);
                if (dates.length > offset) {
                    dOld = dates[dates.length - 1 - offset];
                } else {
                    dOld = dates[0];
                }
            }

            if (!dOld || !dNew) return;

            const rangeHint = document.getElementById('globalRangeHint');
            if (rangeHint) rangeHint.innerHTML = `<i class="bi bi-check-circle me-1 text-success"></i>比較區間：<b>${dOld}</b> → <b>${dNew}</b>；樣本限定主動型 ETF。`;

            let oldRows = globalRawData.filter(d => d.date === dOld);
            let newRows = globalRawData.filter(d => d.date === dNew);

            let newAddedMap = {};
            let deletedMap = {};
            // 全市場異動總覽只計算主動型 ETF。
            let etfSet = sortEtfCodes([...new Set(globalRawData.map(d => d.etf))]).filter(isActiveEtf);

            etfSet.forEach(eCode => {
                let eOld = oldRows.filter(r => r.etf === eCode);
                let eNew = newRows.filter(r => r.etf === eCode);

                let oStocks = eOld.map(r => r.stock);
                let nStocks = eNew.map(r => r.stock);

                nStocks.forEach(s => {
                    if (!oStocks.includes(s)) {
                        let sample = eNew.find(r => r.stock === s);
                        if (sample && isNormalStock(s, sample.name)) {
                            let token = s + "||" + (sample.name || s);
                            if (!newAddedMap[token]) newAddedMap[token] = [];
                            newAddedMap[token].push(eCode);
                        }
                    }
                });

                oStocks.forEach(s => {
                    if (!nStocks.includes(s)) {
                        let sample = eOld.find(r => r.stock === s);
                        if (sample && isNormalStock(s, sample.name)) {
                            let token = s + "||" + (sample.name || s);
                            if (!deletedMap[token]) deletedMap[token] = [];
                            deletedMap[token].push(eCode);
                        }
                    }
                });
            });

            let newArr = Object.keys(newAddedMap).map(k => {
                let [code, name] = k.split("||");
                return { code: code, name: name, etfs: newAddedMap[k] };
            }).sort((a,b) => b.etfs.length - a.etfs.length);

            let delArr = Object.keys(deletedMap).map(k => {
                let [code, name] = k.split("||");
                return { code: code, name: name, etfs: deletedMap[k] };
            }).sort((a,b) => b.etfs.length - a.etfs.length);

            let newHtml = newArr.map(x => {
                let chips = x.etfs.map(e => `<span class="badge bg-light text-danger border me-1"><b>${e}</b></span>`).join('');
                return `<tr>
                    <td class="fw-bold">${x.code} <span class="text-muted small ms-1">${x.name}</span></td>
                    <td>${chips}</td>
                </tr>`;
            }).join('');

            let delHtml = delArr.map(x => {
                let chips = x.etfs.map(e => `<span class="badge bg-light text-secondary border me-1"><b>${e}</b></span>`).join('');
                return `<tr>
                    <td class="fw-bold text-secondary">${x.code} <span class="text-muted small ms-1">${x.name}</span></td>
                    <td>${chips}</td>
                </tr>`;
            }).join('');

            document.getElementById('globalNewBody').innerHTML = newHtml || '<tr><td colspan="2" class="text-center text-muted">無新增成分股紀錄</td></tr>';
            document.getElementById('globalDelBody').innerHTML = delHtml || '<tr><td colspan="2" class="text-center text-muted">無剔除成分股紀錄</td></tr>';
            const newEventCount = Object.values(newAddedMap).reduce((sum, items) => sum + items.length, 0);
            const delEventCount = Object.values(deletedMap).reduce((sum, items) => sum + items.length, 0);
            document.getElementById('globalChangeSummary').innerHTML = `
                <div class="col-6 col-xl-3"><div class="meta-card"><div class="meta-label">主動型 ETF 樣本</div><div class="meta-value">${etfSet.length} 檔</div></div></div>
                <div class="col-6 col-xl-3"><div class="meta-card" style="border-left-color:#dc2626;"><div class="meta-label">新增成分股事件</div><div class="meta-value text-danger">${newEventCount.toLocaleString()}</div></div></div>
                <div class="col-6 col-xl-3"><div class="meta-card" style="border-left-color:#64748b;"><div class="meta-label">剔除成分股事件</div><div class="meta-value text-secondary">${delEventCount.toLocaleString()}</div></div></div>
                <div class="col-6 col-xl-3"><div class="meta-card" style="border-left-color:#7c3aed;"><div class="meta-label">受影響個股種類</div><div class="meta-value">${new Set([...Object.keys(newAddedMap), ...Object.keys(deletedMap)]).size.toLocaleString()}</div></div></div>`;
        }

        function toggleHeatCustomDates() {
            let type = document.getElementById('heatRangeType').value;
            document.getElementById('heatCustomDateGroup').style.display = (type === 'custom') ? 'block' : 'none';
        }

        function loadMarketHeat() {
            let type = document.getElementById('heatRangeType').value;
            let dates = [...new Set(globalRawData.map(d => d.date))].sort((a,b) => new Date(a) - new Date(b));
            if (dates.length < 2) return;

            let dOld = null, dNew = dates[dates.length - 1];
            if (type === 'custom') {
                dOld = document.getElementById('heatStartDate').value;
                dNew = document.getElementById('heatEndDate').value;
            } else {
                let offset = parseInt(type);
                if (dates.length > offset) {
                    dOld = dates[dates.length - 1 - offset];
                } else {
                    dOld = dates[0];
                }
            }

            if (!dOld || !dNew) return;

            let oldRows = globalRawData.filter(d => d.date === dOld);
            let newRows = globalRawData.filter(d => d.date === dNew);

            let stockStats = {};
            let industryStats = {};
            let activeOldRows = oldRows.filter(r => isActiveEtf(r.etf));
            let activeNewRows = newRows.filter(r => isActiveEtf(r.etf));
            let allStocks = [...new Set([...activeOldRows.map(r => r.stock), ...activeNewRows.map(r => r.stock)])];

            allStocks.forEach(sCode => {
                let sample = activeNewRows.find(x => x.stock === sCode) || activeOldRows.find(x => x.stock === sCode);
                if (!sample || !isNormalStock(sample.stock, sample.name)) return;

                let sName = sample.name || (tickerMappingData[sCode] ? tickerMappingData[sCode].name : sCode);
                let isDomestic = /^\\d{4,6}$/.test(sCode.trim());

                let oldVolSum = activeOldRows.filter(x => x.stock === sCode).reduce((acc, r) => acc + toNumber(r.volume), 0);
                let newVolSum = activeNewRows.filter(x => x.stock === sCode).reduce((acc, r) => acc + toNumber(r.volume), 0);
                let diffVol = newVolSum - oldVolSum;

                if (diffVol === 0) return;

                let price = toNumber(sample.price);
                if (price === 0 && isDomestic && twseLiveMarketData[sCode]) {
                    price = getLiveQuote(sCode).price;
                }

                let estAmount = diffVol * price;

                stockStats[sCode] = {
                    code: sCode,
                    name: sName,
                    isDomestic: isDomestic,
                    diffVol: diffVol,
                    price: price,
                    estAmount: estAmount
                };
                const industry = sample.industry || tickerMappingData[sCode]?.industry || '未分類';
                if (!industryStats[industry]) industryStats[industry] = { name: industry, diffVol: 0, estAmount: 0 };
                industryStats[industry].diffVol += diffVol;
                industryStats[industry].estAmount += estAmount;
            });

            let statsArr = Object.values(stockStats);
            const industryArr = Object.values(industryStats);
            let domStats = statsArr.filter(x => x.isDomestic);
            let forStats = statsArr.filter(x => !x.isDomestic);

            // 1. 金額排行
            let domBuyAmt = [...domStats].filter(x => x.diffVol > 0).sort((a,b) => b.estAmount - a.estAmount).slice(0, 10);
            let domSellAmt = [...domStats].filter(x => x.diffVol < 0).sort((a,b) => a.estAmount - b.estAmount).slice(0, 10);
            let forBuyAmt = [...forStats].filter(x => x.diffVol > 0).sort((a,b) => b.estAmount - a.estAmount).slice(0, 10);
            let forSellAmt = [...forStats].filter(x => x.diffVol < 0).sort((a,b) => a.estAmount - b.estAmount).slice(0, 10);

            // 2. 股數/股數排行
            let domBuyVol = [...domStats].filter(x => x.diffVol > 0).sort((a,b) => b.diffVol - a.diffVol).slice(0, 10);
            let domSellVol = [...domStats].filter(x => x.diffVol < 0).sort((a,b) => a.diffVol - b.diffVol).slice(0, 10);
            let forBuyVol = [...forStats].filter(x => x.diffVol > 0).sort((a,b) => b.diffVol - a.diffVol).slice(0, 10);
            let forSellVol = [...forStats].filter(x => x.diffVol < 0).sort((a,b) => a.diffVol - b.diffVol).slice(0, 10);

            let renderHeatTable = (items, isVol, isSell) => {
                if (!items || items.length === 0) return '<tr><td colspan="4" class="text-center text-muted py-3">無排行數據</td></tr>';
                return items.map((item, idx) => {
                    let medalClass = idx === 0 ? "medal-1" : (idx === 1 ? "medal-2" : (idx === 2 ? "medal-3" : "medal-other"));
                    let volText = `${item.diffVol > 0 ? '+' : ''}${item.diffVol.toLocaleString()} ${item.isDomestic ? '股' : '股'}`;
                    let amtText = item.estAmount !== 0 ? `${(item.estAmount / 100000000).toFixed(2)} 億` : '-';
                    let volColor = isSell ? "text-success" : "text-danger";

                    if (isVol) {
                        return `<tr>
                            <td><span class="rank-medal ${medalClass}">${idx+1}</span></td>
                            <td class="fw-bold">${item.code} <span class="text-muted small ms-1">${item.name}</span></td>
                            <td class="text-end font-monospace fw-bold ${volColor}">${volText}</td>
                            <td class="text-end font-monospace">${amtText}</td>
                        </tr>`;
                    } else {
                        return `<tr>
                            <td><span class="rank-medal ${medalClass}">${idx+1}</span></td>
                            <td class="fw-bold">${item.code} <span class="text-muted small ms-1">${item.name}</span></td>
                            <td class="text-end font-monospace fw-bold ${volColor}">${amtText}</td>
                            <td class="text-end font-monospace">${volText}</td>
                        </tr>`;
                    }
                }).join('');
            };

            document.getElementById('heatBuyAmtBodyDom').innerHTML = renderHeatTable(domBuyAmt, false, false);
            document.getElementById('heatSellAmtBodyDom').innerHTML = renderHeatTable(domSellAmt, false, true);
            document.getElementById('heatBuyAmtBodyFor').innerHTML = renderHeatTable(forBuyAmt, false, false);
            document.getElementById('heatSellAmtBodyFor').innerHTML = renderHeatTable(forSellAmt, false, true);

            document.getElementById('heatBuyVolBodyDom').innerHTML = renderHeatTable(domBuyVol, true, false);
            document.getElementById('heatSellVolBodyDom').innerHTML = renderHeatTable(domSellVol, true, true);
            document.getElementById('heatBuyVolBodyFor').innerHTML = renderHeatTable(forBuyVol, true, false);
            document.getElementById('heatSellVolBodyFor').innerHTML = renderHeatTable(forSellVol, true, true);
            const renderIndustryTable = (items, sell) => items.length ? items.slice(0, 10).map((item, idx) => `<tr>
                <td><span class="rank-medal ${idx < 3 ? ['medal-1','medal-2','medal-3'][idx] : 'medal-other'}">${idx + 1}</span></td>
                <td class="fw-bold">${item.name}</td>
                <td class="text-end font-monospace fw-bold ${sell ? 'text-success' : 'text-danger'}">${(item.estAmount / 100000000).toFixed(2)} 億</td>
                <td class="text-end font-monospace">${item.diffVol > 0 ? '+' : ''}${item.diffVol.toLocaleString()} 股</td>
            </tr>`).join('') : '<tr><td colspan="4" class="text-center text-muted py-3">無排行數據</td></tr>';
            document.getElementById('heatIndustryBuyBody').innerHTML = renderIndustryTable(industryArr.filter(x => x.estAmount > 0).sort((a, b) => b.estAmount - a.estAmount), false);
            document.getElementById('heatIndustrySellBody').innerHTML = renderIndustryTable(industryArr.filter(x => x.estAmount < 0).sort((a, b) => a.estAmount - b.estAmount), true);
            const buyStocks = statsArr.filter(item => item.diffVol > 0).length;
            const sellStocks = statsArr.filter(item => item.diffVol < 0).length;
            const netVolume = statsArr.reduce((sum, item) => sum + item.diffVol, 0);
            const netAmount = statsArr.reduce((sum, item) => sum + (item.estAmount || 0), 0);
            document.getElementById('heatSummary').innerHTML = `
                <div class="col-6 col-xl-3"><div class="meta-card"><div class="meta-label">主動型異動個股</div><div class="meta-value">${statsArr.length.toLocaleString()}</div></div></div>
                <div class="col-6 col-xl-3"><div class="meta-card" style="border-left-color:#dc2626;"><div class="meta-label">淨增加個股</div><div class="meta-value text-danger">${buyStocks}</div></div></div>
                <div class="col-6 col-xl-3"><div class="meta-card" style="border-left-color:#16a34a;"><div class="meta-label">淨減少個股</div><div class="meta-value text-success">${sellStocks}</div></div></div>
                <div class="col-6 col-xl-3"><div class="meta-card" style="border-left-color:#7c3aed;"><div class="meta-label">估算淨金額</div><div class="meta-value">${(netAmount / 100000000).toFixed(2)} 億</div><div class="small text-muted">淨數量 ${netVolume.toLocaleString()}</div></div></div>`;
        }

        function renderCompareMatrix() {
            let checkedEtfs = Array.from(document.querySelectorAll('#compareCheckboxContainer input:checked')).map(cb => cb.value);
            
            let placeholder = document.getElementById('comparePlaceholder');
            let summarySec = document.getElementById('compareSummarySection');
            let coreCard = document.getElementById('coreHoldingsCard');
            let uniqueCard = document.getElementById('uniqueHoldingsCard');
            let similarityCard = document.getElementById('compareSimilarityCard');

            if (checkedEtfs.length < 1) {
                placeholder.style.display = 'block';
                summarySec.style.display = 'none';
                coreCard.style.display = 'none';
                uniqueCard.style.display = 'none';
                if (similarityCard) similarityCard.style.display = 'none';
                document.getElementById('compareSelectionSummary').innerHTML = '';
                return;
            }

            placeholder.style.display = 'none';
            summarySec.style.display = 'block';
            coreCard.style.display = 'block';
            uniqueCard.style.display = 'block';

            let stockMap = {};

            checkedEtfs.forEach(eCode => {
                let eData = globalRawData.filter(d => d.etf === eCode);
                let dates = [...new Set(eData.map(d => d.date))].sort((a,b) => new Date(a) - new Date(b));
                if (dates.length === 0) return;

                let latestDate = dates[dates.length - 1];
                let latestRows = eData.filter(d => d.date === latestDate);

                latestRows.forEach(r => {
                    if (!isNormalStock(r.stock, r.name)) return;
                    let sCode = r.stock;
                    let securityKey = getRowSecurityKey(r);
                    let sName = r.name || (tickerMappingData[sCode] ? tickerMappingData[sCode].name : sCode);
                    let w = toNumber(r.weight);

                    if (!stockMap[securityKey]) {
                        stockMap[securityKey] = { code: sCode, name: sName, securityKey: securityKey, aliases: new Set(), etfWeights: {} };
                    }
                    stockMap[securityKey].aliases.add(sCode);
                    if ((!stockMap[securityKey].name || stockMap[securityKey].name === stockMap[securityKey].code) && sName) {
                        stockMap[securityKey].name = sName;
                    }
                    stockMap[securityKey].etfWeights[eCode] = w;
                });
            });

            let totalSelected = checkedEtfs.length;
            let allStocks = Object.values(stockMap);

            if (similarityCard) {
                if (totalSelected < 2) {
                    similarityCard.style.display = 'none';
                } else {
                    const similarityRows = [];
                    for (let i = 0; i < checkedEtfs.length; i++) {
                        for (let j = i + 1; j < checkedEtfs.length; j++) {
                            const codeA = checkedEtfs[i];
                            const codeB = checkedEtfs[j];
                            const getLatestStockRows = code => {
                                const rows = globalRawData.filter(row => row.etf === code);
                                const dates = [...new Set(rows.map(row => row.date))].sort((a, b) => new Date(a) - new Date(b));
                                const latest = dates[dates.length - 1];
                                return rows.filter(row => row.date === latest && isNormalStock(row.stock, row.name));
                            };
                            const rowsA = getLatestStockRows(codeA);
                            const rowsB = getLatestStockRows(codeB);
                            const mapA = new Map(rowsA.map(row => [row.stock, toNumber(row.weight)]));
                            const mapB = new Map(rowsB.map(row => [row.stock, toNumber(row.weight)]));
                            const setA = new Set(mapA.keys());
                            const setB = new Set(mapB.keys());
                            const intersection = [...setA].filter(code => setB.has(code));
                            const unionSize = new Set([...setA, ...setB]).size;
                            const overlapWeight = intersection.reduce((sum, code) => sum + Math.min(mapA.get(code) || 0, mapB.get(code) || 0), 0);
                            similarityRows.push({ codeA, codeB, common: intersection.length, jaccard: unionSize ? intersection.length / unionSize * 100 : 0, overlapWeight });
                        }
                    }
                    similarityRows.sort((a, b) => b.jaccard - a.jaccard || b.overlapWeight - a.overlapWeight);
                    document.getElementById('compareSimilarityBody').innerHTML = similarityRows.map(item => `<tr>
                        <td class="font-monospace fw-bold">${item.codeA} <span class="text-muted small">${getEtfName(item.codeA)}</span></td>
                        <td class="font-monospace fw-bold">${item.codeB} <span class="text-muted small">${getEtfName(item.codeB)}</span></td>
                        <td class="text-end">${item.common}</td>
                        <td class="text-end fw-bold text-primary">${item.jaccard.toFixed(2)}%</td>
                        <td class="text-end fw-bold text-info">${item.overlapWeight.toFixed(2)}%</td>
                    </tr>`).join('') || '<tr><td colspan="5" class="text-center text-muted">無法計算相同度</td></tr>';
                    similarityCard.style.display = 'block';
                }
            }

            const selectedCategoryCount = {};
            checkedEtfs.forEach(code => {
                const category = getEtfCategory(code);
                selectedCategoryCount[category] = (selectedCategoryCount[category] || 0) + 1;
            });
            const categorySummaryText = Object.entries(selectedCategoryCount)
                .map(([category, count]) => `${categoryBadgeHtml(category)} ${count} 檔`)
                .join('　');
            document.getElementById('compareSelectionSummary').innerHTML = `
                <div class="col-12"><div class="card p-3">
                    <div class="d-flex flex-wrap gap-3 align-items-center">
                        <span class="fw-bold text-secondary">目前比較範圍：${totalSelected} 檔 ETF</span>
                        <span class="text-muted">分類組成：${categorySummaryText}</span>
                        <span class="text-muted">涵蓋不重複成分股：${allStocks.length} 檔</span>
                    </div>
                </div></div>`;

            allStocks.forEach(s => {
                s.holdCount = Object.keys(s.etfWeights).length;
                s.sumWeight = Object.values(s.etfWeights).reduce((a,b) => a+b, 0);
                s.avgWeight = s.sumWeight / totalSelected;
            });

            let coreHoldings = allStocks.filter(s => s.holdCount === totalSelected).sort((a,b) => b.sumWeight - a.sumWeight);
            let uniqueHoldings = allStocks.filter(s => s.holdCount < totalSelected).sort((a,b) => b.holdCount - a.holdCount || b.sumWeight - a.sumWeight);

            let topOverlap = [...allStocks].sort((a,b) => b.holdCount - a.holdCount || b.sumWeight - a.sumWeight).slice(0, 3);
            let summaryHtml = topOverlap.map(s => `
                <div class="col-md-4">
                    <div class="summary-card">
                        <div class="d-flex justify-content-between align-items-center mb-2">
                            <span class="badge bg-primary fs-6">${s.code}</span>
                            <span class="fw-bold text-danger">${s.holdCount} / ${totalSelected} 檔 ETF 持有</span>
                        </div>
                        <div class="fw-bold fs-5 text-dark mb-1">${s.name}</div>
                        <div class="small text-muted">平均持股權重: <b class="text-primary">${s.avgWeight.toFixed(2)}%</b> (總和 ${s.sumWeight.toFixed(2)}%)</div>
                    </div>
                </div>
            `).join('');
            document.getElementById('compareSummaryCards').innerHTML = summaryHtml || '<div class="col-12 text-muted">無重疊焦點個股</div>';

            let buildHeader = (elementId) => {
                let html = `<th>股票代號</th><th>股票名稱</th><th class="text-center">共同持有度</th>`;
                checkedEtfs.forEach(e => {
                    let mappedName = getEtfName(e);
                    html += `<th class="text-end font-monospace">${e}<br><span class="fw-normal small text-muted">${mappedName}</span></th>`;
                });
                document.getElementById(elementId).innerHTML = html;
            };

            buildHeader('compareCoreTableHeader');
            buildHeader('compareUniqueTableHeader');

            let buildRow = (s) => {
                let holdPct = Math.round((s.holdCount / totalSelected) * 100);
                let cells = `<tr>
                    <td class="font-monospace fw-bold">${s.code}${s.aliases && s.aliases.size > 1 ? `<div class="small text-muted">別名：${[...s.aliases].join('、')}</div>` : ''}</td>
                    <td class="fw-bold text-secondary">${s.name}</td>
                    <td class="text-center">
                        <span class="badge bg-primary-subtle text-primary fw-bold mb-1">${s.holdCount} / ${totalSelected}</span>
                        <div class="progress" style="height: 4px; width: 60px; margin: 0 auto;">
                            <div class="progress-bar bg-primary" style="width: ${holdPct}%"></div>
                        </div>
                    </td>`;

                checkedEtfs.forEach(e => {
                    const hasHolding = Object.prototype.hasOwnProperty.call(s.etfWeights, e);
                    let w = hasHolding ? toNumber(s.etfWeights[e]) : 0;
                    let styleClass = "weight-none";
                    if (w >= 5.0) styleClass = "weight-high";
                    else if (w >= 2.0) styleClass = "weight-med";
                    else if (hasHolding) styleClass = "weight-low";

                    cells += `<td class="text-end font-monospace ${styleClass}">${hasHolding ? `${w.toFixed(2)}%` : '<span class="text-muted">未持有</span>'}</td>`;
                });
                cells += `</tr>`;
                return cells;
            };

            document.getElementById('compareCoreTableBody').innerHTML = coreHoldings.map(buildRow).join('') || `<tr><td colspan="${3 + totalSelected}" class="text-center text-muted py-3">選定之 ETF 之間無全數重疊的共同核心持股</td></tr>`;
            document.getElementById('compareUniqueTableBody').innerHTML = uniqueHoldings.map(buildRow).join('') || `<tr><td colspan="${3 + totalSelected}" class="text-center text-muted py-3">選定之 ETF 之間無差異化持股</td></tr>`;
        }

        // ==========================================
        // 7. 新增導覽頁：即時折溢價、配息行事曆、三大法人買賣超、資金流向
        // ==========================================

        // --- 7.1 即時折溢價監控 ---
        let currentDiscountFilter = 'all';

        function setDiscountFilter(filterType, btn) {
            currentDiscountFilter = filterType;
            document.querySelectorAll('#discountFilterGroup button').forEach(b => b.classList.remove('active'));
            if (btn) btn.classList.add('active');
            applyDiscountFilters();
        }

        function renderDiscountPremiumView() {
            if (!discountPremiumRaw || !Array.isArray(discountPremiumRaw.data)) return;
            const data = discountPremiumRaw.data;
            const updateTimeEl = document.getElementById('discountUpdateTime');
            if (updateTimeEl) updateTimeEl.innerText = discountPremiumRaw.updated_at || '無資料';

            // KPI 計算
            const totalCount = data.length;
            const severePremiums = data.filter(d => Number(d.ratio || 0) >= 1.0);
            const severeDiscounts = data.filter(d => Number(d.ratio || 0) <= -1.0);
            const maxPrem = [...data].sort((a,b) => Number(b.ratio || 0) - Number(a.ratio || 0))[0];
            const maxDisc = [...data].sort((a,b) => Number(a.ratio || 0) - Number(b.ratio || 0))[0];

            const kpiContainer = document.getElementById('discountKpiCards');
            if (kpiContainer) {
                kpiContainer.innerHTML = [
                    ['監控總數', totalCount, '檔 ETF', 'text-primary'],
                    ['⚠️ 嚴重溢價 (≥1%)', severePremiums.length, '檔需警惕追高', 'text-danger'],
                    ['💎 嚴重折價 (≤-1%)', severeDiscounts.length, '檔享折價安全邊際', 'text-success'],
                    ['偏離極值', maxPrem ? `+${Number(maxPrem.ratio).toFixed(2)}%` : '無資料', maxPrem ? `${maxPrem.code} ${maxPrem.name.slice(0,6)}` : '', 'text-warning']
                ].map(item => `<div class="col-6 col-xl-3"><div class="meta-card"><div class="meta-label">${item[0]}</div><div class="meta-value ${item[3]}">${item[1]}</div><div class="small text-muted mt-1">${item[2]}</div></div></div>`).join('');
            }

            // Top 10 溢價 (追高警示榜)
            const topPrem = [...data].sort((a,b) => Number(b.ratio || 0) - Number(a.ratio || 0)).slice(0, 10);
            const topPremBody = document.getElementById('topPremiumsBody');
            if (topPremBody) {
                topPremBody.innerHTML = topPrem.map(item => `<tr>
                    <td class="font-monospace fw-bold text-danger">${item.code}</td>
                    <td class="fw-bold">${item.name}</td>
                    <td class="text-end font-monospace">$${Number(item.trade_price).toFixed(2)}</td>
                    <td class="text-end font-monospace text-primary">$${Number(item.nav).toFixed(2)}<span class="nav-source-badge nav-src-official">官方/iNAV</span></td>
                    <td class="text-end font-monospace fw-bold text-danger">+${Number(item.ratio).toFixed(2)}%</td>
                    <td class="text-center"><span class="badge bg-danger">${item.status}</span></td>
                    <td class="text-center"><button class="btn btn-outline-primary btn-sm py-0" onclick="navigateToEtf('${item.code}')">查看</button></td>
                </tr>`).join('') || '<tr><td colspan="7" class="text-center text-muted">無資料</td></tr>';
            }

            // Top 10 折價 (撿便宜機會榜)
            const topDisc = [...data].sort((a,b) => Number(a.ratio || 0) - Number(b.ratio || 0)).slice(0, 10);
            const topDiscBody = document.getElementById('topDiscountsBody');
            if (topDiscBody) {
                topDiscBody.innerHTML = topDisc.map(item => `<tr>
                    <td class="font-monospace fw-bold text-success">${item.code}</td>
                    <td class="fw-bold">${item.name}</td>
                    <td class="text-end font-monospace">$${Number(item.trade_price).toFixed(2)}</td>
                    <td class="text-end font-monospace text-primary">$${Number(item.nav).toFixed(2)}<span class="nav-source-badge nav-src-official">官方/iNAV</span></td>
                    <td class="text-end font-monospace fw-bold text-success">${Number(item.ratio).toFixed(2)}%</td>
                    <td class="text-center"><span class="badge bg-success">${item.status}</span></td>
                    <td class="text-center"><button class="btn btn-outline-primary btn-sm py-0" onclick="navigateToEtf('${item.code}')">查看</button></td>
                </tr>`).join('') || '<tr><td colspan="7" class="text-center text-muted">無資料</td></tr>';
            }

            applyDiscountFilters();
        }

        function applyDiscountFilters() {
            if (!discountPremiumRaw || !Array.isArray(discountPremiumRaw.data)) return;
            const query = (document.getElementById('discountSearchInput')?.value || '').trim().toUpperCase();
            const sortType = document.getElementById('discountSortSelect')?.value || 'ratio_desc';

            let filtered = discountPremiumRaw.data.filter(item => {
                if (query && !item.code.toUpperCase().includes(query) && !item.name.toUpperCase().includes(query)) return false;
                if (currentDiscountFilter === 'severe_premium') return Number(item.ratio || 0) >= 1.0;
                if (currentDiscountFilter === 'severe_discount') return Number(item.ratio || 0) <= -1.0;
                if (currentDiscountFilter === 'listed') return item.market_type === '上市';
                if (currentDiscountFilter === 'otc') return item.market_type === '上櫃';
                return true;
            });

            filtered.sort((a, b) => {
                const ra = Number(a.ratio || 0), rb = Number(b.ratio || 0);
                const pa = Number(a.trade_price || 0), pb = Number(b.trade_price || 0);
                const na = Number(a.nav || 0), nb = Number(b.nav || 0);
                if (sortType === 'ratio_desc') return rb - ra;
                if (sortType === 'ratio_asc') return ra - rb;
                if (sortType === 'price_desc') return pb - pa;
                if (sortType === 'nav_desc') return nb - na;
                return 0;
            });

            const countEl = document.getElementById('discountTableCount');
            if (countEl) countEl.innerText = `符合條件：${filtered.length} 檔 ETF`;

            const tbody = document.getElementById('discountTableBody');
            if (tbody) {
                tbody.innerHTML = filtered.map(item => {
                    const rVal = Number(item.ratio || 0);
                    const rCol = rVal > 0 ? 'text-danger' : (rVal < 0 ? 'text-success' : 'text-muted');
                    const diffVal = Number(item.diff || 0);
                    const diffCol = diffVal > 0 ? 'text-danger' : (diffVal < 0 ? 'text-success' : 'text-muted');
                    let bClass = 'bg-secondary';
                    if (item.status && item.status.includes('嚴重溢價')) bClass = 'bg-danger';
                    else if (item.status && item.status.includes('嚴重折價')) bClass = 'bg-success';
                    else if (item.status && item.status.includes('溢價')) bClass = 'bg-warning text-dark';
                    else if (item.status && item.status.includes('折價')) bClass = 'bg-info text-dark';
                    return `<tr>
                        <td class="font-monospace fw-bold">${item.code}</td>
                        <td class="fw-bold">${item.name}</td>
                        <td><span class="badge bg-light text-secondary border">${item.market_type || '無資料'}</span></td>
                        <td class="text-end font-monospace fw-bold">$${Number(item.trade_price).toFixed(2)}</td>
                        <td class="text-end font-monospace text-primary fw-bold">$${Number(item.nav).toFixed(2)}<span class="nav-source-badge nav-src-official">官方/iNAV</span></td>
                        <td class="text-end font-monospace ${diffCol}">${diffVal > 0 ? '+' : ''}${diffVal.toFixed(2)}</td>
                        <td class="text-end font-monospace fw-bold ${rCol}">${rVal > 0 ? '+' : ''}${rVal.toFixed(2)}%</td>
                        <td class="text-center"><span class="badge ${bClass}">${item.status}</span></td>
                        <td class="text-end font-monospace text-muted">${Number(item.prev_nav || 0) > 0 ? `$${Number(item.prev_nav).toFixed(2)}` : '無資料'}</td>
                        <td class="small text-muted font-monospace">${item.time || '無資料'}</td>
                        <td class="text-center"><button class="btn btn-outline-primary btn-sm py-0" onclick="navigateToEtf('${item.code}')">查看籌碼</button></td>
                    </tr>`;
                }).join('') || '<tr><td colspan="11" class="text-center text-muted py-4">無符合條件之折溢價資料</td></tr>';
            }
        }

        // --- 7.2 ETF 除權息與配息行事曆 ---
        let currentDividendFilter = 'all';

        function setDividendFilter(filterType, btn) {
            currentDividendFilter = filterType;
            document.querySelectorAll('#dividendFilterGroup button').forEach(b => b.classList.remove('active'));
            if (btn) btn.classList.add('active');
            applyDividendFilters();
        }

        function renderDividendCalendarView() {
            if (!dividendCalendarRaw || !Array.isArray(dividendCalendarRaw.events)) return;
            const events = dividendCalendarRaw.events;
            const updateTimeEl = document.getElementById('dividendUpdateTime');
            if (updateTimeEl) updateTimeEl.innerText = dividendCalendarRaw.updated_at || '-';

            // KPI 計算
            const totalEvents = events.length;
            const maxDiv = [...events].sort((a,b) => Number(b.cash_dividend || 0) - Number(a.cash_dividend || 0))[0];
            const sortedByDate = [...events].sort((a,b) => a.ex_date.localeCompare(b.ex_date));
            const todayKey = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Taipei' }).format(new Date());
            const upcomingEvents = sortedByDate.filter(item => item.ex_date >= todayKey);
            const nearestEvent = upcomingEvents[0];
            const etfCount = events.filter(e => e.code.startsWith('00')).length;

            const kpiContainer = document.getElementById('dividendKpiCards');
            if (kpiContainer) {
                kpiContainer.innerHTML = [
                    ['預告除權息總數', totalEvents, '筆日程事件', 'text-primary'],
                    ['最高每股配息', maxDiv ? `$${maxDiv.cash_dividend_str} 元` : '-', maxDiv ? `${maxDiv.code} ${maxDiv.name}` : '', 'text-success'],
                    ['最近除息日期', nearestEvent ? nearestEvent.ex_date : '-', nearestEvent ? `${nearestEvent.code} ${nearestEvent.name}` : '', 'text-warning'],
                    ['ETF 除息檔數', etfCount, `個股 ${totalEvents - etfCount} 檔`, 'text-info']
                ].map(item => `<div class="col-6 col-xl-3"><div class="meta-card"><div class="meta-label">${item[0]}</div><div class="meta-value ${item[3]}">${item[1]}</div><div class="small text-muted mt-1">${item[2]}</div></div></div>`).join('');
            }

            // 近期除息時間軸 (Timeline Cards)
            const timelineContainer = document.getElementById('dividendTimelineCards');
            if (timelineContainer) {
                const upcoming = upcomingEvents.slice(0, 6);
                timelineContainer.innerHTML = upcoming.map(item => `
                    <div class="col-md-4 col-lg-2">
                        <div class="card p-3 h-100 border-start border-warning border-3 shadow-sm bg-light">
                            <div class="d-flex justify-content-between align-items-center mb-1">
                                <span class="badge bg-warning text-dark font-monospace">${item.ex_date}</span>
                                <span class="small text-muted">${item.ex_type || '除息'}</span>
                            </div>
                            <div class="fw-bold fs-6 font-monospace text-primary">${item.code}</div>
                            <div class="fw-bold small text-truncate" title="${item.name}">${item.name}</div>
                            <div class="mt-2 text-success fw-bold fs-5">$${item.cash_dividend_str} <span class="fs-6 text-muted">元</span></div>
                            <div class="small text-muted mt-1">最後買進: <b>${item.last_buy_date}</b></div>
                            <div class="mt-2"><button class="btn btn-outline-secondary btn-sm w-100 py-0" onclick="navigateToSecurity('${item.code}')">查看詳情</button></div>
                        </div>
                    </div>
                `).join('') || '<div class="col-12 text-muted">目前無預告日程</div>';
            }

            applyDividendFilters();
        }

        function applyDividendFilters() {
            if (!dividendCalendarRaw || !Array.isArray(dividendCalendarRaw.events)) return;
            const query = (document.getElementById('dividendSearchInput')?.value || '').trim().toUpperCase();
            const sortType = document.getElementById('dividendSortSelect')?.value || 'date_asc';

            let filtered = dividendCalendarRaw.events.filter(item => {
                if (query && !item.code.toUpperCase().includes(query) && !item.name.toUpperCase().includes(query)) return false;
                const isEtf = item.code.startsWith('00');
                if (currentDividendFilter === 'etf' && !isEtf) return false;
                if (currentDividendFilter === 'stock' && isEtf) return false;
                return true;
            });

            filtered.sort((a, b) => {
                if (sortType === 'date_asc') return a.ex_date.localeCompare(b.ex_date);
                if (sortType === 'date_desc') return b.ex_date.localeCompare(a.ex_date);
                if (sortType === 'cash_desc') return Number(b.cash_dividend || 0) - Number(a.cash_dividend || 0);
                return 0;
            });

            const countEl = document.getElementById('dividendTableCount');
            if (countEl) countEl.innerText = `符合條件：${filtered.length} 筆除息日程`;

            const tbody = document.getElementById('dividendTableBody');
            if (tbody) {
                tbody.innerHTML = filtered.map(item => `<tr>
                    <td class="font-monospace fw-bold text-warning">${item.ex_date}</td>
                    <td class="font-monospace fw-bold text-dark">${item.last_buy_date}</td>
                    <td class="font-monospace fw-bold text-primary">${item.code}</td>
                    <td class="fw-bold">${item.name}</td>
                    <td><span class="badge ${item.code.startsWith('00') ? 'bg-primary' : 'bg-secondary'}">${item.code.startsWith('00') ? 'ETF' : '個股'}</span></td>
                    <td><span class="badge bg-light text-secondary border">${item.ex_type || '除息'}</span></td>
                    <td class="text-end font-monospace fw-bold text-success fs-6">$${item.cash_dividend_str}</td>
                    <td class="text-end font-monospace text-muted">${item.ref_price && item.ref_price !== '0.00' ? `$${item.ref_price}` : '-'}</td>
                    <td class="text-center"><button class="btn btn-outline-primary btn-sm py-0" onclick="navigateToSecurity('${item.code}')">查看</button></td>
                </tr>`).join('') || '<tr><td colspan="9" class="text-center text-muted py-4">無符合條件之除息預告</td></tr>';
            }
        }

        // --- 7.3 三大法人買賣超日報 ---
        let currentInstFilter = 'all';
        let currentInstMetric = 'amount';

        function instLots(item, key) { return Number(item?.[`${key}_lots`] || 0); }
        function instShares(item, key) {
            return Number(item?.[`${key}_shares`] || 0);
        }
        function instAmount(item, key) {
            // 法人金額固定使用「變動股數 × ETF History 均價」。
            // 不使用 lots，避免金額小 1,000 倍。
            const shares = instShares(item, key);
            const price = Number(
                item?.average_price
                || item?.price
                || item?.close
                || item?.last_price
                || twseLiveMarketData[item?.code]?.price
                || 0
            );
            if (shares !== 0 || item?.[`${key}_shares`] !== undefined) {
                return shares * price;
            }
            // 舊快照相容：若尚未有 shares，才讀取既有 amount；不再以 lots 估算。
            const candidates = [`${key}_amount`, `${key}_value`, `${key}_amt`];
            for (const field of candidates) {
                if (item && item[field] !== undefined && item[field] !== null && item[field] !== '') return Number(item[field]) || 0;
            }
            return 0;
        }
        // 三大法人合計固定依同一檔標的的三個法人欄位相加，與證交所 T86 口徑一致。
        function instTotalAmount(item) {
            return instAmount(item, 'foreign') + instAmount(item, 'trust') + instAmount(item, 'dealer');
        }
        function instTotalLots(item) {
            return instLots(item, 'foreign') + instLots(item, 'trust') + instLots(item, 'dealer');
        }
        function instTotalShares(item) {
            if (item?.total_shares !== undefined && item?.total_shares !== null) {
                return Number(item.total_shares) || 0;
            }
            return instShares(item, 'foreign') + instShares(item, 'trust') + instShares(item, 'dealer');
        }
        function instValue(item, key) {
            if (key === 'total') return currentInstMetric === 'amount' ? instTotalAmount(item) : instTotalLots(item);
            return currentInstMetric === 'amount' ? instAmount(item, key) : instLots(item, key);
        }
        function fmtInstValue(value) {
            const n = Number(value || 0);
            if (currentInstMetric === 'amount') return `${n >= 0 ? '+' : ''}${(n / 100000000).toFixed(2)} 億`;
            return `${n >= 0 ? '+' : ''}${n.toLocaleString()} 張`;
        }
        function instColor(value) { return value > 0 ? 'text-danger' : (value < 0 ? 'text-success' : 'text-muted'); }

        function setInstMetric(metric, btn) {
            currentInstMetric = metric;
            document.querySelectorAll('#instMetricGroup button').forEach(b => b.classList.remove('active', 'btn-primary'));
            document.querySelectorAll('#instMetricGroup button').forEach(b => b.classList.add('btn-outline-primary'));
            if (btn) { btn.classList.add('active', 'btn-primary'); btn.classList.remove('btn-outline-primary'); }
            renderInstitutionalView();
        }

        function setInstFilter(filterType, btn) {
            currentInstFilter = filterType;
            document.querySelectorAll('#instFilterGroup button').forEach(b => b.classList.remove('active'));
            if (btn) btn.classList.add('active');
            applyInstFilters();
        }

        function renderInstitutionalView() {
            if (!institutionalRaw || !Array.isArray(institutionalRaw.data)) return;
            const data = institutionalRaw.data;
            const tradeDateEl = document.getElementById('instTradeDate');
            if (tradeDateEl) tradeDateEl.innerText = institutionalRaw.date || '-';

            // KPI 以金額優先，張數放在副標；沒有金額欄位時以價格×張數估算。
            const sumForeign = data.reduce((sum, d) => sum + instAmount(d, 'foreign'), 0);
            const sumTrust = data.reduce((sum, d) => sum + instAmount(d, 'trust'), 0);
            const sumDealer = data.reduce((sum, d) => sum + instAmount(d, 'dealer'), 0);
            const sumTotal = data.reduce((sum, d) => sum + instAmount(d, 'total'), 0);
            const lotForeign = data.reduce((sum, d) => sum + instLots(d, 'foreign'), 0);
            const lotTrust = data.reduce((sum, d) => sum + instLots(d, 'trust'), 0);
            const lotDealer = data.reduce((sum, d) => sum + instLots(d, 'dealer'), 0);
            const lotTotal = data.reduce((sum, d) => sum + instLots(d, 'total'), 0);
            const fmtKpiAmount = (n) => `${n > 0 ? '+' : ''}${(n / 100000000).toFixed(2)} 億`;
            const kpiContainer = document.getElementById('instKpiCards');
            if (kpiContainer) {
                const side = (key, positive) => data.reduce((sum, item) => {
                    const value = key === 'total' ? instTotalAmount(item) : instAmount(item, key);
                    return sum + (positive ? Math.max(value, 0) : Math.min(value, 0));
                }, 0);
                const sideLots = (key, positive) => data.reduce((sum, item) => {
                    const value = key === 'total' ? instTotalLots(item) : instLots(item, key);
                    return sum + (positive ? Math.max(value, 0) : Math.min(value, 0));
                }, 0);
                const kpiGroups = [
                    ['外資及陸資', 'foreign', '國際資金進出'],
                    ['投信', 'trust', 'ETF 換股動能'],
                    ['自營商', 'dealer', '含避險與自行買賣'],
                    ['三大法人合計', 'total', '全市場']
                ];
                const cards = [];
                kpiGroups.forEach(([label, key, note]) => {
                    const buy = side(key, true), sell = side(key, false);
                    cards.push([`${label}買超`, fmtKpiAmount(buy), `${note}｜${sideLots(key, true).toLocaleString()} 張`, 'text-danger']);
                    cards.push([`${label}賣超`, fmtKpiAmount(sell), `${note}｜${sideLots(key, false).toLocaleString()} 張`, 'text-success']);
                });
                kpiContainer.innerHTML = cards.map(item => `<div class="col-6 col-xl-3"><div class="meta-card"><div class="meta-label">${item[0]}</div><div class="meta-value ${item[3]}">${item[1]}</div><div class="small text-muted mt-1">${item[2]}</div></div></div>`).join('');
            }

            // Top 10 投信買超
            const topTrust = [...data].sort((a,b) => instValue(b, 'trust') - instValue(a, 'trust')).slice(0, 10);
            const trustBody = document.getElementById('topTrustBuyBody');
            if (trustBody) {
                trustBody.innerHTML = topTrust.map(item => `<tr>
                    <td><b class="font-monospace">${item.code}</b> <span class="small text-muted">${item.name.slice(0,6)}</span></td>
                    <td class="text-end font-monospace fw-bold ${instColor(instValue(item, 'trust'))}">${fmtInstValue(instValue(item, 'trust'))}</td>
                    <td class="text-end font-monospace ${instColor(instValue(item, 'total'))}">${fmtInstValue(instValue(item, 'total'))}</td>
                    <td class="text-center"><button class="btn btn-outline-primary btn-sm py-0" onclick="navigateToSecurity('${item.code}')">查</button></td>
                </tr>`).join('');
            }

            // Top 10 外資買超
            const topForeign = [...data].sort((a,b) => instValue(b, 'foreign') - instValue(a, 'foreign')).slice(0, 10);
            const foreignBody = document.getElementById('topForeignBuyBody');
            if (foreignBody) {
                foreignBody.innerHTML = topForeign.map(item => `<tr>
                    <td><b class="font-monospace">${item.code}</b> <span class="small text-muted">${item.name.slice(0,6)}</span></td>
                    <td class="text-end font-monospace fw-bold ${instColor(instValue(item, 'foreign'))}">${fmtInstValue(instValue(item, 'foreign'))}</td>
                    <td class="text-end font-monospace ${instColor(instValue(item, 'total'))}">${fmtInstValue(instValue(item, 'total'))}</td>
                    <td class="text-center"><button class="btn btn-outline-primary btn-sm py-0" onclick="navigateToSecurity('${item.code}')">查</button></td>
                </tr>`).join('');
            }

            // Top 10 三大法人合計買超
            const topTotal = [...data].sort((a,b) => instValue(b, 'total') - instValue(a, 'total')).slice(0, 10);
            const totalBody = document.getElementById('topTotalBuyBody');
            if (totalBody) {
                totalBody.innerHTML = topTotal.map(item => `<tr>
                    <td><b class="font-monospace">${item.code}</b> <span class="small text-muted">${item.name.slice(0,6)}</span></td>
                    <td class="text-end font-monospace fw-bold ${instColor(instValue(item, 'total'))}">${fmtInstValue(instValue(item, 'total'))}</td>
                    <td class="text-end font-monospace ${instColor(instValue(item, 'trust'))}">${fmtInstValue(instValue(item, 'trust'))}</td>
                    <td class="text-center"><button class="btn btn-outline-primary btn-sm py-0" onclick="navigateToSecurity('${item.code}')">查</button></td>
                </tr>`).join('');
            }

            const renderInstRank = (metricKey, sell) => {
                const rows = data.filter(item => (sell ? instValue(item, metricKey) < 0 : instValue(item, metricKey) > 0))
                    .sort((a, b) => sell ? instValue(a, metricKey) - instValue(b, metricKey) : instValue(b, metricKey) - instValue(a, metricKey)).slice(0, 10);
                return rows.map(item => `<tr>
                    <td class="px-2"><b class="font-monospace">${item.code}</b> <span class="small text-muted">${String(item.name || '').slice(0, 5)}</span></td>
                    <td class="text-end font-monospace fw-bold ${instColor(instValue(item, metricKey))}">${fmtInstValue(instValue(item, metricKey))}</td>
                    <td class="text-center"><button class="btn btn-outline-primary btn-sm py-0" onclick="navigateToSecurity('${item.code}')">查</button></td>
                </tr>`).join('') || '<tr><td colspan="3" class="text-center text-muted py-3">無資料</td></tr>';
            };
            [['topForeignBuyBody', 'foreign', false], ['topForeignSellBody', 'foreign', true],
             ['topTrustBuyBody', 'trust', false], ['topTrustSellBody', 'trust', true],
             ['topTotalBuyBody', 'total', false], ['topTotalSellBody', 'total', true]].forEach(([id, key, sell]) => {
                const el = document.getElementById(id); if (el) el.innerHTML = renderInstRank(key, sell);
            });

            const unit = currentInstMetric === 'amount' ? '金額' : '張數';
            [['topTrustMetricHead', `投信買超${unit}`], ['topTrustTotalHead', `合計${unit}`],
             ['topForeignMetricHead', `外資買超${unit}`], ['topForeignTotalHead', `合計${unit}`],
             ['topTotalMetricHead', `合計買超${unit}`], ['topTotalTrustHead', `投信${unit}`]].forEach(([id, text]) => {
                const el = document.getElementById(id); if (el) el.innerText = text;
            });
            applyInstFilters();
        }

        function applyInstFilters() {
            if (!institutionalRaw || !Array.isArray(institutionalRaw.data)) return;
            const query = (document.getElementById('instSearchInput')?.value || '').trim().toUpperCase();
            const sortType = document.getElementById('instSortSelect')?.value || 'total_desc';

            let filtered = institutionalRaw.data.filter(item => {
                if (query && !item.code.toUpperCase().includes(query) && !item.name.toUpperCase().includes(query)) return false;
                if (currentInstFilter === 'etf' && !item.is_etf) return false;
                if (currentInstFilter === 'stock' && item.is_etf) return false;
                return true;
            });

            filtered.sort((a, b) => {
                if (sortType === 'total_desc') return instValue(b, 'total') - instValue(a, 'total');
                if (sortType === 'total_asc') return instValue(a, 'total') - instValue(b, 'total');
                if (sortType === 'trust_desc') return instValue(b, 'trust') - instValue(a, 'trust');
                if (sortType === 'foreign_desc') return instValue(b, 'foreign') - instValue(a, 'foreign');
                if (sortType === 'dealer_desc') return instValue(b, 'dealer') - instValue(a, 'dealer');
                return 0;
            });

            const countEl = document.getElementById('instTableCount');
            if (countEl) countEl.innerText = `符合條件：${filtered.length} 檔標的`;

            const tbody = document.getElementById('instTableBody');
            if (tbody) {
                const fmtCell = (item, key) => {
                    const n = instValue(item, key);
                    return `<td class="text-end font-monospace fw-bold ${instColor(n)}">${fmtInstValue(n)}</td>`;
                };
                tbody.innerHTML = filtered.map(item => `<tr>
                    <td class="font-monospace fw-bold">${item.code}</td>
                    <td class="fw-bold">${item.name}</td>
                    <td><span class="badge ${item.is_etf ? 'bg-primary' : 'bg-secondary'}">${item.is_etf ? 'ETF' : '個股'}</span></td>
                    ${fmtCell(item, 'foreign')}
                    ${fmtCell(item, 'trust')}
                    ${fmtCell(item, 'dealer')}
                    ${fmtCell(item, 'total')}
                    <td class="text-center"><button class="btn btn-outline-primary btn-sm py-0" onclick="navigateToSecurity('${item.code}')">查看分析</button></td>
                </tr>`).join('') || '<tr><td colspan="8" class="text-center text-muted py-4">無符合條件之法人買賣超資料</td></tr>';
                const unit = currentInstMetric === 'amount' ? '金額' : '張';
                [['instForeignHead', `外資及陸資 (${unit})`], ['instTrustHead', `投信買賣超 (${unit})`], ['instDealerHead', `自營商買賣超 (${unit})`], ['instTotalHead', `三大法人合計 (${unit})`]].forEach(([id, text]) => { const el = document.getElementById(id); if (el) el.innerText = text; });
            }
        }

        function getInstitutionalIndustry(code) {
            const direct = tickerMappingData?.[code];
            const mappedKey = direct ? code : Object.keys(tickerMappingData || {}).find(key => getSecurityIdentityKey(key) === getSecurityIdentityKey(code));
            const mapped = direct || (mappedKey ? tickerMappingData[mappedKey] : null);
            if (mapped && typeof mapped === 'object' && (mapped.industry || mapped.sector)) return mapped.industry || mapped.sector;
            const row = (globalRawData || []).find(item => String(item.stock || '') === String(code) && item.industry);
            return row?.industry || '未分類';
        }

        function formatAmount(n) {
            const value = Number(n || 0);
            return `${value >= 0 ? '+' : ''}${(value / 100000000).toFixed(2)} 億`;
        }

        function renderIndustryInstitutionalView() {
            if (!institutionalRaw || !Array.isArray(institutionalRaw.data)) return;
            const groups = {};
            institutionalRaw.data.forEach(item => {
                // 產業法人分析只統計個股，ETF 留在三大法人明細與資金流向頁。
                if (item.is_etf === true || String(item.code || '').startsWith('00')) return;
                const industry = getInstitutionalIndustry(item.code) || item.industry || item.sector || '未分類';
                if (!groups[industry]) groups[industry] = {
                    industry,
                    foreign: 0,
                    trust: 0,
                    dealer: 0,
                    total: 0,
                    foreignLots: 0,
                    trustLots: 0,
                    dealerLots: 0,
                    totalLots: 0,
                    totalShares: 0,
                    buy: 0,
                    sell: 0
                };
                const g = groups[industry];
                g.foreign += instAmount(item, 'foreign');
                g.trust += instAmount(item, 'trust');
                g.dealer += instAmount(item, 'dealer');
                g.foreignLots += instLots(item, 'foreign');
                g.trustLots += instLots(item, 'trust');
                g.dealerLots += instLots(item, 'dealer');
                const total = instTotalAmount(item);
                g.total += total;
                g.totalLots += instTotalLots(item);
                g.totalShares += instTotalShares(item);
                if (total > 0) g.buy += 1;
                if (total < 0) g.sell += 1;
            });
            window.industryInstitutionalRows = Object.values(groups).sort((a, b) => b.total - a.total);
            const dateEl = document.getElementById('industryInstDate');
            if (dateEl) dateEl.innerText = `交易日期：${institutionalRaw.date || '-'}`;
            const buy = window.industryInstitutionalRows.reduce((sum, row) => sum + Math.max(row.total, 0), 0);
            const sell = window.industryInstitutionalRows.reduce((sum, row) => sum + Math.min(row.total, 0), 0);
            const topBuy = window.industryInstitutionalRows.find(row => row.total > 0);
            const topSell = [...window.industryInstitutionalRows].sort((a, b) => a.total - b.total).find(row => row.total < 0);
            const kpi = document.getElementById('industryKpiCards');
            if (kpi) kpi.innerHTML = [
                ['法人淨買超產業', topBuy ? topBuy.industry : '-', topBuy ? formatAmount(topBuy.total) : '-', 'text-danger'],
                ['法人淨賣超產業', topSell ? topSell.industry : '-', topSell ? formatAmount(topSell.total) : '-', 'text-success'],
                ['產業買超總額', formatAmount(buy), '依合計金額統計', 'text-danger'],
                ['產業賣超總額', formatAmount(sell), '依合計金額統計', 'text-success']
            ].map(item => `<div class="col-6 col-xl-3"><div class="meta-card"><div class="meta-label">${item[0]}</div><div class="fw-bold ${item[3]}">${item[1]}</div><div class="meta-value ${item[3]}">${item[2]}</div></div></div>`).join('');
            applyIndustryFilter();
        }

        function applyIndustryFilter() {
            const query = (document.getElementById('industrySearchInput')?.value || '').trim().toUpperCase();
            const rows = (window.industryInstitutionalRows || []).filter(row => !query || row.industry.toUpperCase().includes(query));
            const buyBody = document.getElementById('industryBuyTopBody');
            const sellBody = document.getElementById('industrySellTopBody');
            const rowHtml = (row, index, isSell) => `<tr>
                <td><span class="rank-medal medal-${index < 3 ? index + 1 : 'other'}">${index + 1}</span></td>
                <td class="fw-bold">${row.industry}</td>
                <td class="text-end font-monospace fw-bold ${isSell ? 'text-success' : 'text-danger'}">${formatAmount(row.total)}</td>
                <td class="text-end font-monospace">${row.totalShares > 0 ? '+' : ''}${row.totalShares.toLocaleString()} 股</td>
            </tr>`;
            const buyRows = rows.filter(row => row.total > 0).sort((a, b) => b.total - a.total).slice(0, 10);
            const sellRows = rows.filter(row => row.total < 0).sort((a, b) => a.total - b.total).slice(0, 10);
            if (buyBody) buyBody.innerHTML = buyRows.map((row, index) => rowHtml(row, index, false)).join('') || '<tr><td colspan="4" class="text-center text-muted py-4">無買超產業</td></tr>';
            if (sellBody) sellBody.innerHTML = sellRows.map((row, index) => rowHtml(row, index, true)).join('') || '<tr><td colspan="4" class="text-center text-muted py-4">無賣超產業</td></tr>';
        }

        // --- 7.4 發行單位數與資金流向 ---
        function renderSharesFlowView() {
            if (!sharesFlowRaw || !Array.isArray(sharesFlowRaw.data)) return;
            const data = sharesFlowRaw.data;
            const tradeDateEl = document.getElementById('flowTradeDate');
            if (tradeDateEl) tradeDateEl.innerText = sharesFlowRaw.date || '-';
            const updateTimeEl = document.getElementById('flowUpdateTime');
            if (updateTimeEl) updateTimeEl.innerText = sharesFlowRaw.updated_at || '-';

            // KPI 計算
            const totalAum = data.reduce((sum, d) => sum + Number(d.aum_billion || 0), 0);
            const totalLots = data.reduce((sum, d) => sum + Number(d.total_lots || 0), 0);
            const maxInflow = [...data].sort((a,b) => Number(b.net_flow_billion || 0) - Number(a.net_flow_billion || 0))[0];
            const maxOutflow = [...data].sort((a,b) => Number(a.net_flow_billion || 0) - Number(b.net_flow_billion || 0))[0];

            const kpiContainer = document.getElementById('flowKpiCards');
            if (kpiContainer) {
                kpiContainer.innerHTML = [
                    ['全市場 ETF 總規模 (AUM)', `${totalAum.toFixed(1)} 億元`, `總發行 ${Number(totalLots).toLocaleString()} 張`, 'text-primary'],
                    ['單日吸金王 (淨流入)', maxInflow && maxInflow.net_flow_billion > 0 ? `+${maxInflow.net_flow_billion.toFixed(3)} 億元` : '-', maxInflow ? `${maxInflow.code} ${maxInflow.name.slice(0,8)}` : '', 'text-danger'],
                    ['資金撤退最多 (淨流出)', maxOutflow && maxOutflow.net_flow_billion < 0 ? `${maxOutflow.net_flow_billion.toFixed(3)} 億元` : '-', maxOutflow ? `${maxOutflow.code} ${maxOutflow.name.slice(0,8)}` : '', 'text-success'],
                    ['統計檔數', `${data.length} 檔 ETF`, '臺灣證券交易所 MIS 資料', 'text-info']
                ].map(item => `<div class="col-6 col-xl-3"><div class="meta-card"><div class="meta-label">${item[0]}</div><div class="meta-value ${item[3]}">${item[1]}</div><div class="small text-muted mt-1">${item[2]}</div></div></div>`).join('');
            }

            // Top 10 資產規模 (巨無霸榜)
            const topScale = [...data].sort((a,b) => Number(b.aum_billion || 0) - Number(a.aum_billion || 0)).slice(0, 10);
            const topScaleBody = document.getElementById('topScaleBody');
            if (topScaleBody) {
                topScaleBody.innerHTML = topScale.map(item => `<tr>
                    <td><b class="font-monospace">${item.code}</b> <span class="small text-muted">${item.name.slice(0,6)}</span></td>
                    <td class="text-end font-monospace fw-bold text-primary">${Number(item.aum_billion).toFixed(2)}</td>
                    <td class="text-end font-monospace small">${Number(item.total_lots).toLocaleString()}</td>
                    <td class="text-center"><button class="btn btn-outline-primary btn-sm py-0" onclick="navigateToEtf('${item.code}')">查</button></td>
                </tr>`).join('');
            }

            // Top 10 單日資金吸金王 (淨流入)
            const topInflow = [...data].filter(d => Number(d.net_flow_billion || 0) > 0).sort((a,b) => Number(b.net_flow_billion || 0) - Number(a.net_flow_billion || 0)).slice(0, 10);
            const topInflowBody = document.getElementById('topInflowBody');
            if (topInflowBody) {
                topInflowBody.innerHTML = topInflow.map(item => `<tr>
                    <td><b class="font-monospace">${item.code}</b> <span class="small text-muted">${item.name.slice(0,6)}</span></td>
                    <td class="text-end font-monospace fw-bold text-danger">+${Number(item.net_flow_billion).toFixed(3)}</td>
                    <td class="text-end font-monospace small text-danger">+${Number(item.change_lots).toLocaleString()}</td>
                    <td class="text-center"><button class="btn btn-outline-primary btn-sm py-0" onclick="navigateToEtf('${item.code}')">查</button></td>
                </tr>`).join('') || '<tr><td colspan="4" class="text-center text-muted">無淨流入</td></tr>';
            }

            // Top 10 單日資金撤退榜 (淨流出)
            const topOutflow = [...data].filter(d => Number(d.net_flow_billion || 0) < 0).sort((a,b) => Number(a.net_flow_billion || 0) - Number(b.net_flow_billion || 0)).slice(0, 10);
            const topOutflowBody = document.getElementById('topOutflowBody');
            if (topOutflowBody) {
                topOutflowBody.innerHTML = topOutflow.map(item => `<tr>
                    <td><b class="font-monospace">${item.code}</b> <span class="small text-muted">${item.name.slice(0,6)}</span></td>
                    <td class="text-end font-monospace fw-bold text-success">${Number(item.net_flow_billion).toFixed(3)}</td>
                    <td class="text-end font-monospace small text-success">${Number(item.change_lots).toLocaleString()}</td>
                    <td class="text-center"><button class="btn btn-outline-primary btn-sm py-0" onclick="navigateToEtf('${item.code}')">查</button></td>
                </tr>`).join('') || '<tr><td colspan="4" class="text-center text-muted">無淨流出</td></tr>';
            }

            applyFlowFilters();
        }

        function applyFlowFilters() {
            if (!sharesFlowRaw || !Array.isArray(sharesFlowRaw.data)) return;
            const query = (document.getElementById('flowSearchInput')?.value || '').trim().toUpperCase();
            const sortType = document.getElementById('flowSortSelect')?.value || 'aum_desc';

            let filtered = sharesFlowRaw.data.filter(item => {
                if (query && !item.code.toUpperCase().includes(query) && !item.name.toUpperCase().includes(query)) return false;
                return true;
            });

            filtered.sort((a, b) => {
                const aumA = Number(a.aum_billion || 0), aumB = Number(b.aum_billion || 0);
                const flowA = Number(a.net_flow_billion || 0), flowB = Number(b.net_flow_billion || 0);
                const lotsA = Number(a.total_lots || 0), lotsB = Number(b.total_lots || 0);
                const chgA = Number(a.change_lots || 0), chgB = Number(b.change_lots || 0);
                if (sortType === 'aum_desc') return aumB - aumA;
                if (sortType === 'inflow_desc') return flowB - flowA;
                if (sortType === 'outflow_desc') return flowA - flowB;
                if (sortType === 'units_desc') return lotsB - lotsA;
                if (sortType === 'change_desc') return chgB - chgA;
                return 0;
            });

            const countEl = document.getElementById('flowTableCount');
            if (countEl) countEl.innerText = `符合條件：${filtered.length} 檔 ETF`;

            const tbody = document.getElementById('flowTableBody');
            if (tbody) {
                tbody.innerHTML = filtered.map(item => {
                    const flowVal = Number(item.net_flow_billion || 0);
                    const flowCol = flowVal > 0 ? 'text-danger' : (flowVal < 0 ? 'text-success' : 'text-muted');
                    const chgLots = Number(item.change_lots || 0);
                    const chgCol = chgLots > 0 ? 'text-danger' : (chgLots < 0 ? 'text-success' : 'text-muted');
                    return `<tr>
                        <td class="font-monospace fw-bold">${item.code}</td>
                        <td class="fw-bold">${item.name}</td>
                        <td class="text-end font-monospace">$${Number(item.price || 0).toFixed(2)}</td>
                        <td class="text-end font-monospace text-primary">$${Number(item.nav || 0).toFixed(2)}</td>
                        <td class="text-end font-monospace">${Number(item.total_lots || 0).toLocaleString()}</td>
                        <td class="text-end font-monospace fw-bold ${chgCol}">${chgLots > 0 ? '+' : ''}${chgLots.toLocaleString()}</td>
                        <td class="text-end font-monospace fw-bold text-primary">${Number(item.aum_billion || 0).toFixed(2)}</td>
                        <td class="text-end font-monospace fw-bold ${flowCol}">${flowVal > 0 ? '+' : ''}${flowVal.toFixed(3)}</td>
                        <td class="small text-muted font-monospace">${item.time || '-'}</td>
                        <td class="text-center"><button class="btn btn-outline-primary btn-sm py-0" onclick="navigateToEtf('${item.code}')">查看籌碼</button></td>
                    </tr>`;
                }).join('') || '<tr><td colspan="10" class="text-center text-muted py-4">無符合條件之單位數與流向資料</td></tr>';
            }
        }

        // --- 7.5 通用跨介面導覽捷徑 ---
        function navigateToEtf(code) {
            switchTab('content-a', 'tab-a');
            selectEtf(code);
        }

        function navigateToSecurity(code) {
            if (code.startsWith('00')) {
                navigateToEtf(code);
            } else {
                switchTab('content-b', 'tab-b');
                const inp = document.getElementById('stockSearchInput');
                if (inp) {
                    inp.value = code;
                    searchStockDistribution();
                }
            }
        }

      </script>
    </body>
    </html>
    """

    html_template = html_template.replace("__DATA_PLACEHOLDER__", json_data)\
                                 .replace("__TWSE_PLACEHOLDER__", twse_json)\
                                 .replace("__TICKER_PLACEHOLDER__", ticker_json)\
                                 .replace("__ETF_NAME_PLACEHOLDER__", etf_name_json)\
                                 .replace("__ETF_CATEGORY_PLACEHOLDER__", etf_category_json)\
                                 .replace("__PRICE_HISTORY_PLACEHOLDER__", price_history_json)\
                                 .replace("__GEMINI_PLACEHOLDER__", gemini_insight_json)\
                                 .replace("__GEMINI_BY_ETF_PLACEHOLDER__", gemini_by_etf_json)\
                                 .replace("__ETF_TTM_DIV_PLACEHOLDER__", etf_ttm_div_json)\
                                 .replace("__APP_UPDATED_AT_PLACEHOLDER__", snapshot_updated_json)\
                                 .replace("__DISCOUNT_PLACEHOLDER__", discount_json)\
                                 .replace("__DIVIDEND_PLACEHOLDER__", dividend_json)\
                                 .replace("__INSTITUTIONAL_PLACEHOLDER__", institutional_json)\
                                 .replace("__SHARES_FLOW_PLACEHOLDER__", shares_flow_json)

    # 互動頁面包含 JavaScript 與 Chart.js；使用 components.html 可確保
    # Streamlit Cloud 重新整理後仍能執行嵌入腳本，避免 data URL iframe 黑屏。
    components.html(html_template, height=1200, scrolling=True)

if __name__ == "__main__":
    main()

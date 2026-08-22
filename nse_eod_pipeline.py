import pandas as pd
import os
import re
import json
import csv 
from flask import Flask, jsonify, send_file, request,send_from_directory
from flask_cors import CORS
from supabase import create_client, Client
from datetime import datetime
from db_router import upsert_options_radar
from math_core import calculate_itm_gravity

# --- 1. SUPABASE CONNECTION KEYS ---
SUPABASE_URL = "https://ikiekqdnjlcpxsistwxl.supabase.co"  # Replace with your URL
SUPABASE_KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6ImlraWVrcWRuamxjcHhzaXN0d3hsIiwicm9sZSI6InNlcnZpY2Vfcm9sZSIsImlhdCI6MTc4NDgwMzQ3NCwiZXhwIjoyMTAwMzc5NDc0fQ.FMdwJUhbQh4Cav60qf5YQGvsgsKAKOxaS42kqcZ3rgE"                        # Replace with your Anon Key

# ---> THIS IS THE MISSING LINE <---
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

app = Flask(__name__)
CORS(app) 
# 1. Import the router we just built (Place this at the very top of nse_eod_pipeline.py)
from db_router import upsert_options_radar
import csv # (or pandas, depending on how you read the file)

def process_nse_file(filepath):
    # This is the master list that will hold all the rows
    parsed_records = []
    
    # 2. Your existing logic to open and read the file
    with open(filepath, 'r') as file:
        reader = csv.DictReader(file)
        
        for row in reader:
            # 3. Extract the actual values from your file dynamically
            # (Make sure to convert strings to floats/ints where needed)
            scrip = row['SYMBOL']
            expiry = row['EXPIRY_DATE']
            time = row['TIMESTAMP']
            strike = float(row['STRIKE_PR'])
            
            spot = float(row['UNDERLYING_VAL'])
            call_oi = int(row['CE_OI'])
            call_price = float(row['CE_LTP'])
            put_oi = int(row['PE_OI'])
            put_price = float(row['PE_LTP'])
            
            cash_vol = int(row['CASH_VOL'] if 'CASH_VOL' in row else 0)
            
            # 4. Pack them into the exact tuple shape required by the V2 database
            data_tuple = (scrip, expiry, time, strike, spot, call_oi, call_price, put_oi, put_price, cash_vol)
            
            # Add to the master list
            parsed_records.append(data_tuple)
            
    # 5. THE INTEGRATION POINT: Send the fully populated list to Supabase
    print(f"File parsed. Sending {len(parsed_records)} strikes to the database...")
    upsert_options_radar(parsed_records)

# Example execution trigger
### --- NEW: SUPABASE INJECTION 1 (IMPORT ROUTER & SETUP) --- ###
from db_router import upsert_options_radar
#################################################################

def load_multiple_bhavcopies(filepaths, cash_filepaths=[]):
    """Iterates through a list of CSVs and stitches them into a time-series payload."""
    dashboard_payload = {}
    
    # --- NEW: TRACKER FOR DYNAMIC LIQUIDITY BASELINE ---
    rolling_oi_history = {}
    
    ### --- NEW: SUPABASE INJECTION 2 (MASTER PAYLOAD LIST) --- ###
    db_records_to_upsert = []
    ###############################################################
    
    for i, filepath in enumerate(filepaths):

        if not os.path.exists(filepath):
            print(f"Warning: Skipping missing file {filepath}")
            continue

        # 1. Extract the Date from the filename using Regex
        match = re.search(r'(\d{8})', filepath)
        if match:
            date_str = match.group(1)
            time_label = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:8]} [EOD]"
            
            ### --- NEW: SUPABASE INJECTION 3 (FORMAT TIMESTAMP) --- ###
            # PostgreSQL requires standard timestamp format: YYYY-MM-DD HH:MM:SS
            db_timestamp = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:8]} 15:30:00"
            ############################################################
        else:
            time_label = f"Unknown Date [EOD]"
            db_timestamp = "2026-01-01 15:30:00"
            
        print(f"Crunching data for {time_label}...")

        # --- CASH DATA PRE-LOADER (RUNS ONCE PER DAY) ---
        cash_data_dict = {}
        cash_filepath = cash_filepaths[i] if i < len(cash_filepaths) else None
        
        if cash_filepath:
            if not os.path.exists(cash_filepath):
                print(f"MISSING CASH FILE: {cash_filepath}")
            else:
                try:
                    cash_df = pd.read_csv(cash_filepath, low_memory=False)
                    cash_df.columns = cash_df.columns.str.strip()
                    
                    if 'SERIES' in cash_df.columns and 'SYMBOL' in cash_df.columns:
                        cash_df['SERIES'] = cash_df['SERIES'].astype(str).str.strip()
                        cash_df['SYMBOL'] = cash_df['SYMBOL'].astype(str).str.strip()
                        
                        eq_df = cash_df[cash_df['SERIES'] == 'EQ']
                        print(f"Sanitization complete: Found {len(eq_df)} EQ records in {os.path.basename(cash_filepath)}")
                        
                        for _, row in eq_df.iterrows():
                            sym = row['SYMBOL']
                            deliv = 0.0
                            
                            if 'DELIV_PER' in cash_df.columns:
                                val = str(row['DELIV_PER']).strip()
                                if val not in ['-', 'NaN', '', 'nan']:
                                    deliv = float(val)
                            elif 'DELIV_QTY' in cash_df.columns and 'TTL_TRD_QNTY' in cash_df.columns:
                                dq_val = str(row['DELIV_QTY']).strip()
                                tq_val = str(row['TTL_TRD_QNTY']).strip()
                                if dq_val not in ['-', 'NaN', '', 'nan'] and tq_val not in ['-', 'NaN', '', 'nan']:
                                    tq = float(tq_val)
                                    if tq > 0:
                                        deliv = (float(dq_val) / tq) * 100
                                        
                            cash_data_dict[sym] = round(deliv, 2)
                except Exception as e:
                    print(f"Cash data extraction failed for {cash_filepath}: {e}")
        # -----------------------------------------------------

        # 2. Load the F&O CSV
        df = pd.read_csv(filepath, low_memory=False)
        df.columns = df.columns.str.strip()

        fno_data = df[df['FinInstrmTp'].isin(['STO', 'STF', 'IDO', 'IDF'])]
        unique_scrips = fno_data['TckrSymb'].dropna().unique().tolist()
        unique_scrips.sort()

        for scrip in unique_scrips:
            if scrip not in dashboard_payload:
                dashboard_payload[scrip] = {
                    "timestamps": [],
                    "data": []
                }

            scrip_df = fno_data[fno_data['TckrSymb'] == scrip]
            
            spot_prices = scrip_df['UndrlygPric'].dropna()
            current_spot = float(spot_prices.iloc[0]) if not spot_prices.empty else 0.0
            
            # --- OFFENSIVE MOMENTUM (FUTURES EXTRACTION) ---
            futures_df = scrip_df[scrip_df['FinInstrmTp'].isin(['STF', 'IDF'])]
            future_price = current_spot
            future_oi = 0
            
            if not futures_df.empty:
                fut_expiries = futures_df['XpryDt'].dropna().unique().tolist()
                try:
                    sorted_fut_expiries = sorted(fut_expiries, key=lambda d: datetime.strptime(d, '%d-%b-%Y'))
                except:
                    sorted_fut_expiries = sorted(fut_expiries)
                    
                if sorted_fut_expiries:
                    near_fut = futures_df[futures_df['XpryDt'] == sorted_fut_expiries[0]]
                    if not near_fut.empty:
                        if 'ClsPric' in near_fut.columns:
                            future_price = float(near_fut['ClsPric'].iloc[0])
                        elif 'SttlmPric' in near_fut.columns:
                            future_price = float(near_fut['SttlmPric'].iloc[0])
                        
                        future_oi = int(near_fut['OpnIntrst'].sum())
            
            premium_discount = round(future_price - current_spot, 2)
            # -----------------------------------------------
            
            options_df = scrip_df[scrip_df['FinInstrmTp'].isin(['STO', 'IDO'])]
            
            unique_expiries = options_df['XpryDt'].dropna().unique().tolist()
            
            try:
                sorted_expiries = sorted(unique_expiries, key=lambda d: datetime.strptime(d, '%d-%b-%Y'))
            except:
                sorted_expiries = sorted(unique_expiries)

            expiry_payload = []
            
            for exp in sorted_expiries:
                exp_df = options_df[options_df['XpryDt'] == exp]
                calls_df = exp_df[exp_df['OptnTp'] == 'CE']
                puts_df  = exp_df[exp_df['OptnTp'] == 'PE']

                call_walls = calls_df.groupby('StrkPric')['OpnIntrst'].sum().to_dict()
                put_walls = puts_df.groupby('StrkPric')['OpnIntrst'].sum().to_dict()

                ### --- NEW: SUPABASE INJECTION 4 (EXTRACT OPTION PRICES) --- ###
                # We need Option LTP for the database. NSE uses 'ClsPric' or 'SttlmPric'
                price_col = 'ClsPric' if 'ClsPric' in exp_df.columns else 'SttlmPric'
                call_prices = calls_df.groupby('StrkPric')[price_col].first().to_dict() if price_col in calls_df.columns else {}
                put_prices = puts_df.groupby('StrkPric')[price_col].first().to_dict() if price_col in puts_df.columns else {}
                
                # Format expiry to PostgreSQL Date (YYYY-MM-DD)
                try:
                    db_exp_date = datetime.strptime(exp, '%d-%b-%Y').strftime('%Y-%m-%d')
                except:
                    db_exp_date = exp
                #################################################################

                all_strikes = sorted(list(set(list(call_walls.keys()) + list(put_walls.keys()))))
                
                # --- ACTIVE BATTLE ZONE FILTER (+/- 5%) ---
                lower_bound = current_spot * 0.95
                upper_bound = current_spot * 1.05
                    
                filtered_call_oi = 0
                filtered_put_oi = 0
                    
                for strike_str in all_strikes:
                    strike_val = float(strike_str)
                    if lower_bound <= strike_val <= upper_bound:
                        filtered_call_oi += call_walls.get(strike_str, 0)
                        filtered_put_oi += put_walls.get(strike_str, 0)
                            
                active_pcr = round(filtered_put_oi / filtered_call_oi, 2) if filtered_call_oi > 0 else 0.0             
                
                # --- TRUE GRAVITY & STRETCH (RUBBER BAND) ---
                pain_dict = {}
                for curr_str in all_strikes:
                    curr_val = float(curr_str)
                    pain = 0
                    for s_str in all_strikes:
                        s_val = float(s_str)
                        if curr_val > s_val:
                            pain += call_walls.get(s_str, 0) * (curr_val - s_val)
                        elif curr_val < s_val:
                            pain += put_walls.get(s_str, 0) * (s_val - curr_val)
                    pain_dict[curr_val] = pain
                        
                    sorted_pain = sorted(pain_dict.items(), key=lambda x: x[1])
                    
                    if len(sorted_pain) >= 3:
                        s1, p1 = sorted_pain[0]
                        s2, p2 = sorted_pain[1]
                        s3, p3 = sorted_pain[2]
                        
                        w1 = 1.0 / (p1 + 1) if (p1 + 1) != 0 else 0
                        w2 = 1.0 / (p2 + 1) if (p2 + 1) != 0 else 0
                        w3 = 1.0 / (p3 + 1) if (p3 + 1) != 0 else 0
                        
                        weight_sum = w1 + w2 + w3
                        true_gravity = (s1*w1 + s2*w2 + s3*w3) / weight_sum if weight_sum > 0 else float(s1)
                    else:
                        true_gravity = float(sorted_pain[0][0]) if sorted_pain else float(current_spot)
                        
                    true_gravity = round(true_gravity, 2)
                    stretch_points = round(current_spot - true_gravity, 2)
                    
                    # --- DYNAMIC TENSION (OI-WEIGHTED Z-SCORE) ---
                    total_oi = 0
                    variance_sum = 0
                    
                    for strike_str in all_strikes:
                        total_oi += call_walls.get(strike_str, 0) + put_walls.get(strike_str, 0)
                        
                    if total_oi > 0:
                        for strike_str in all_strikes:
                            strike_val = float(strike_str)
                            strike_oi = call_walls.get(strike_str, 0) + put_walls.get(strike_str, 0)
                            variance_sum += strike_oi * ((strike_val - true_gravity) ** 2)
                            
                        oi_variance = variance_sum / total_oi
                        oi_std_dev = oi_variance ** 0.5
                    else:
                        oi_std_dev = 1.0
                        
                    if oi_std_dev == 0:
                        oi_std_dev = 1.0
                        
                    tension_score = round(abs(stretch_points) / oi_std_dev, 2)
                    notional_capital = total_oi * current_spot
                    passed_gate_1 = notional_capital >= 500000000 
                    
                    if scrip not in rolling_oi_history:
                        rolling_oi_history[scrip] = []
                        
                    past_avg_oi = sum(rolling_oi_history[scrip]) / len(rolling_oi_history[scrip]) if rolling_oi_history[scrip] else total_oi
                    
                    passed_gate_2 = True
                    if past_avg_oi > 0:
                        rvol = total_oi / past_avg_oi
                        if rvol < 0.35: 
                            passed_gate_2 = False
                            
                    is_liquid = bool(passed_gate_1 and passed_gate_2)
                    
                    rolling_oi_history[scrip].append(total_oi)
                    if len(rolling_oi_history[scrip]) > 5:
                        rolling_oi_history[scrip].pop(0)

                strike_data = []
                for strike in all_strikes:
                    s_val = float(strike)
                    c_oi = int(call_walls.get(strike, 0))
                    p_oi = int(put_walls.get(strike, 0))
                    
                    strike_data.append({
                        "strike": s_val,
                        "call_oi": c_oi,
                        "put_oi": p_oi
                    })
                    
                    ### --- NEW: SUPABASE INJECTION 5 (BUILD DB RECORD) --- ###
                    c_price = float(call_prices.get(strike, 0.0))
                    p_price = float(put_prices.get(strike, 0.0))
                    
                    # Fetch delivery percentage for this specific scrip
                    current_delivery = cash_data_dict.get(scrip, 0.0)
                    
                    # Format exactly 13 items for the local MySQL Cargo Hold:
                    # scrip, expiry, time, strike, spot, call_oi, call_price, put_oi, put_price, cash_vol, future_price, future_oi, delivery_pct
                    db_tuple = (
                        scrip, 
                        db_exp_date, 
                        db_timestamp, 
                        s_val, 
                        current_spot, 
                        c_oi, 
                        c_price, 
                        p_oi, 
                        p_price, 
                        0,               # cash_volume placeholder at the strike level
                        future_price, 
                        future_oi, 
                        current_delivery
                    )
                    db_records_to_upsert.append(db_tuple)
                    ###########################################################

                min_pain = float('inf')
                max_pain_strike = 0
                
                for simulated_expiry in all_strikes:
                    total_pain = 0
                    for k in strike_data:
                        if k['strike'] < simulated_expiry:
                            total_pain += (simulated_expiry - k['strike']) * k['call_oi']
                        elif k['strike'] > simulated_expiry:
                            total_pain += (k['strike'] - simulated_expiry) * k['put_oi']
                            
                    if total_pain < min_pain:
                        min_pain = total_pain
                        max_pain_strike = simulated_expiry
                        
                 # --- ACTIVATE THE ITM GRAVITY ENGINE ---
                itm_metrics = calculate_itm_gravity(strike_data, current_spot)
 
                expiry_payload.append({
                    "expiry_date": exp,
                    "max_pain": max_pain_strike,
                    "active_pcr": active_pcr,
                    "true_gravity": true_gravity,     
                    "stretch_points": stretch_points, 
                    "oi_std_dev": round(oi_std_dev, 2),
                    "tension_score": tension_score,
                    "is_liquid": is_liquid,
                    "strikes": strike_data,
                    # ADD THE NEW DATA TO THE JSON PAYLOAD:
                    "itm_net_gravity": itm_metrics["net_itm_gravity"],
                    "itm_call_mass": itm_metrics["call_exposure_mass"],
                    "itm_put_mass": itm_metrics["put_exposure_mass"]
                })
                
            delivery_pct = cash_data_dict.get(scrip, 0.0)

            dashboard_payload[scrip]["timestamps"].append(time_label)
            dashboard_payload[scrip]["data"].append({
                "spot_price": current_spot,
                "future_price": future_price,
                "future_oi": future_oi,
                "premium": premium_discount,
                "delivery_pct": delivery_pct, 
                "expiries": expiry_payload 
            })

    ### --- NEW: SUPABASE INJECTION 6 (EXECUTE MASSIVE UPSERT) --- ###
    if db_records_to_upsert:
        print(f"Supabase Gateway Active: Upserting {len(db_records_to_upsert)} rows...")
        try:
            upsert_options_radar(db_records_to_upsert)
        except Exception as e:
            print(f"CRITICAL: Supabase Upsert Failed -> {e}")
    ##################################################################

    return dashboard_payload


# --- 2. FLASK SERVER (THE API) ---

# Global variable to hold our data in memory so we don't read the CSV on every refresh
FORENSIC_DATA = {}

@app.route('/api/data')
def get_dashboard_data():
    """Intercepts Keycard, verifies via Supabase SDK, fetches Vault, and filters Data."""
    
    auth_header = request.headers.get('Authorization')
    
    if not auth_header or not auth_header.startswith('Bearer '):
        print("BOUNCER ALERT: Missing or malformed Keycard.")
        return jsonify({"error": "Access Denied."}), 401
        
    token = auth_header.split(' ')[1]
    
    try:
        # 1. Ask the official Supabase Server to verify the Keycard directly
        user_response = supabase.auth.get_user(token)
        
        # If the token is fake or expired, the line above will throw an error and jump to the except block.
        # If valid, we extract the verified UUID directly from Supabase's response.
        user_uuid = user_response.user.id
        
        # 2. Query the Vault Holdings table for this exact UUID
        db_response = supabase.table('vault_holdings').select('scrip_symbol').eq('user_id', user_uuid).execute()

         # Extract the rows and mathematically deduplicate them using set()
        raw_list = [row['scrip_symbol'] for row in db_response.data]
        user_watchlist = list(set(raw_list))        
        if not user_watchlist:
            print(f"Vault is empty for user: {user_uuid}")
            return jsonify({}) # Vault is empty

        # 3. Filter the massive EOD engine data
        filtered_payload = {}
        for scrip in user_watchlist:
            if scrip in FORENSIC_DATA:
                filtered_payload[scrip] = FORENSIC_DATA[scrip]
        scrips = list(dict.fromkeys(user_watchlist))  # Deduplicates ['RELIANCE', 'HDFCBANK', 'RELIANCE', ...] -> ['RELIANCE', 'HDFCBANK']
        print(f"Vault securely delivered for user: {user_uuid} | Scrips: {user_watchlist}")
        return jsonify(filtered_payload)
        
    except Exception as e:
        print(f"BOUNCER ALERT: Keycard rejected by Supabase! Error: {e}")
        return jsonify({"error": "Fraudulent keycard detected."}), 403

@app.route('/api/vault', methods=['GET'])
def get_user_vault():
    # 1. Intercept the Keycard from the incoming browser request
    auth_header = request.headers.get('Authorization')
    
    if not auth_header or not auth_header.startswith('Bearer '):
        return jsonify({"error": "No keycard provided. Access Denied."}), 401

    # Strip the word "Bearer " to get just the token
    token = auth_header.split(' ')[1]

    try:
        # 2. Verify the Keycard mathematically using your Secret
        decoded_token = jwt.decode(
            token,  
            algorithms=["HS256"], 
            audience="authenticated"
        )
        
        # 3. Extract the UUID
        user_uuid = decoded_token['sub']
        
        # 4. Success! Now query the database for this specific UUID
        # vault_data = db.query("SELECT * FROM vault_holdings WHERE user_id = ?", user_uuid)
        
        print(f"Vault unlocked securely for user: {user_uuid}")
        
        return jsonify({
            "message": "Success", 
            "user_id": user_uuid,
            "data": "Here is your F&O radar data."
        })
        
    except jwt.ExpiredSignatureError:
        return jsonify({"error": "Session expired. Please log in again."}), 401
    except jwt.InvalidTokenError:
        # If a hacker tries to forge a Keycard, the math fails and trips this alarm
        return jsonify({"error": "Fraudulent keycard detected."}), 403

@app.route('/')
def serve_dashboard():
    """Serves the HTML UI."""
    # Ensure oi_timelapse.html is in the same folder as this script
    return send_file('oi_timelapse.html')

@app.route('/favicon.ico')
def favicon():
    return send_from_directory(os.path.join(app.root_path, 'static'),
                               'favicon.ico', mimetype='image/vnd.microsoft.icon')


if __name__ == '__main__':
    # Your existing F&O files
    TARGET_CSVS = [
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260715.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260717.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260722.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260729.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260805.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260807.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260810.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260811.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260812.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260813.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260814.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260817.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260818.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260819.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\BhavCopy_NSE_FO_20260820.csv"
    ]
    
    # NEW: Download the "sec_bhavdata_full" files for the exact same dates and map them here
    CASH_CSVS = [
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260715.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260717.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260722.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260729.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260805.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260807.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260810.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260811.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260812.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260813.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260814.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260817.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260818.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260819.csv",
        r"C:\Users\Dell 7520\Desktop\marketFENCE\sec_bhavdata_full_20260820.csv"
    ]
    
    print("Booting Market Edge Time-Lapse Engine...")
CACHE_FILE = "master_vault_cache.json"

# --- THE INSTANT BOOT ROUTER ---
if os.path.exists(CACHE_FILE):
    print("Found Cache! Loading instantaneous data from master_vault_cache.json...")
    with open(CACHE_FILE, 'r') as f:
        # Assuming your Flask app uses a global dictionary variable named 'dashboard_payload' or 'globalData'
        # Replace 'global_dashboard_payload' with whatever variable name your API route actually returns
        FORENSIC_DATA = json.load(f) 
    print("Success! UI is ready in milliseconds.")
else:
    print("Cache missing. Booting Market Edge Time-Lapse Engine (CSV)...")
    # Replace the arguments here with your actual file list variables
    FORENSIC_DATA = load_multiple_bhavcopies(TARGET_CSVS, CASH_CSVS)
    
    # Save the heavy lifting so we never have to do it again
    with open(CACHE_FILE, 'w') as f:
        json.dump(FORENSIC_DATA, f)
    print("Cache built successfully! Next boot will be instant.")
    
if FORENSIC_DATA:
        print(f"Success! Time-lapse loaded for {len(FORENSIC_DATA)} F&O scrips.")
        print("Server starting on http://127.0.0.1:5000")
        app.run(host='0.0.0.0', port=5000, debug=True)
else:
        print("Engine failed to start: No data loaded.")
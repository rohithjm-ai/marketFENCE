# Example execution trigger
# process_nse_file("path/to/today_nse_data.csv")
# --- 1. DATA EXTRACTION & PROCESSING ---

def load_multiple_bhavcopies(filepaths, cash_filepaths=[]):
    """Iterates through a list of CSVs and stitches them into a time-series payload."""
    dashboard_payload = {}
    
    # --- NEW: TRACKER FOR DYNAMIC LIQUIDITY BASELINE ---
    rolling_oi_history = {}
    
    for i, filepath in enumerate(filepaths):

        if not os.path.exists(filepath):
            print(f"Warning: Skipping missing file {filepath}")
            continue

        # 1. Extract the Date from the filename using Regex
        match = re.search(r'(\d{8})', filepath)
        if match:
            date_str = match.group(1)
            time_label = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:8]} [EOD]"
        else:
            time_label = f"Unknown Date [EOD]"
            
        print(f"Crunching data for {time_label}...")

        # --- NEW: CASH DATA PRE-LOADER (RUNS ONCE PER DAY) ---
        cash_data_dict = {}
        cash_filepath = cash_filepaths[i] if i < len(cash_filepaths) else None
        
        if cash_filepath:
            if not os.path.exists(cash_filepath):
                print(f"MISSING CASH FILE: {cash_filepath}")
            else:
                try:
                    cash_df = pd.read_csv(cash_filepath, low_memory=False)
                    # 1. Strip all column headers
                    cash_df.columns = cash_df.columns.str.strip()
                    
                    if 'SERIES' in cash_df.columns and 'SYMBOL' in cash_df.columns:
                        # 2. Forcibly strip whitespace from the column values
                        cash_df['SERIES'] = cash_df['SERIES'].astype(str).str.strip()
                        cash_df['SYMBOL'] = cash_df['SYMBOL'].astype(str).str.strip()
                        
                        # 3. Filter for standard equities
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
                    # Isolate the Near-Month Future
                    near_fut = futures_df[futures_df['XpryDt'] == sorted_fut_expiries[0]]
                    if not near_fut.empty:
                        # Extract the Closing Price (accounting for different NSE headers)
                        if 'ClsPric' in near_fut.columns:
                            future_price = float(near_fut['ClsPric'].iloc[0])
                        elif 'SttlmPric' in near_fut.columns:
                            future_price = float(near_fut['SttlmPric'].iloc[0])
                        
                        future_oi = int(near_fut['OpnIntrst'].sum())
            
            premium_discount = round(future_price - current_spot, 2)
            # -----------------------------------------------
            options_df = scrip_df[scrip_df['FinInstrmTp'].isin(['STO', 'IDO'])]
            
            # --- MULTI-EXPIRY 3D GROUPING ---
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

                all_strikes = sorted(list(set(list(call_walls.keys()) + list(put_walls.keys()))))
                    # --- NEW: ACTIVE BATTLE ZONE FILTER (+/- 5%) ---
                lower_bound = current_spot * 0.95
                upper_bound = current_spot * 1.05
                    
                filtered_call_oi = 0
                filtered_put_oi = 0
                    
                for strike_str in all_strikes:
                    strike_val = float(strike_str)
                    if lower_bound <= strike_val <= upper_bound:
                        # Using your exact variable names here
                        filtered_call_oi += call_walls.get(strike_str, 0)
                        filtered_put_oi += put_walls.get(strike_str, 0)
                            
                    # Safely calculate the pure PCR
                active_pcr = round(filtered_put_oi / filtered_call_oi, 2) if filtered_call_oi > 0 else 0.0             
                # --- NEW: TRUE GRAVITY & STRETCH (RUBBER BAND) ---
                pain_dict = {}
                    # Calculate the pain curve across all strikes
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
                        # Inverse-weighted average of the 3 lowest pain points to find the decimal center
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
                    
                    # The Stretch: Positive means Spot is above Gravity (Bullish Stretch)
                    stretch_points = round(current_spot - true_gravity, 2)
                    # -------------------------------------------------
                    # ... [existing true_gravity and stretch_points code] ...
                    
                    # --- NEW: DYNAMIC TENSION (OI-WEIGHTED Z-SCORE) ---
                    total_oi = 0
                    variance_sum = 0
                    
                    # Step 1: Get total weight (Total OI across all strikes)
                    for strike_str in all_strikes:
                        total_oi += call_walls.get(strike_str, 0) + put_walls.get(strike_str, 0)
                        
                    if total_oi > 0:
                        # Step 2: Calculate OI-weighted variance from True Gravity
                        for strike_str in all_strikes:
                            strike_val = float(strike_str)
                            strike_oi = call_walls.get(strike_str, 0) + put_walls.get(strike_str, 0)
                            variance_sum += strike_oi * ((strike_val - true_gravity) ** 2)
                            
                        oi_variance = variance_sum / total_oi
                        oi_std_dev = oi_variance ** 0.5
                    else:
                        oi_std_dev = 1.0 # Failsafe
                        
                    if oi_std_dev == 0:
                        oi_std_dev = 1.0 # Prevent division by zero if all OI is on one strike
                        
                    # Step 3: The Tension Score (Z-Score)
                    # Formula: Absolute Stretch / Standard Deviation
                    tension_score = round(abs(stretch_points) / oi_std_dev, 2)
                    
                    # --- NEW: DUAL-GATE LIQUIDITY FILTER ---
                    # Gate 1: Absolute Capital Floor (Notional Value of Expiry)
                    # Assuming OpnIntrst is raw shares: Total Expiry OI * Spot Price = Rupee Capital
                    notional_capital = total_oi * current_spot
                    # Set floor to ₹50 Crores (500,000,000 INR) of deployed capital minimum
                    passed_gate_1 = notional_capital >= 500000000 
                    
                    # Gate 2: Relative Volume (RVOL) Context
                    # Track the scrip's total option volume across dates
                    if scrip not in rolling_oi_history:
                        rolling_oi_history[scrip] = []
                        
                    # Get historical average before adding today's data
                    past_avg_oi = sum(rolling_oi_history[scrip]) / len(rolling_oi_history[scrip]) if rolling_oi_history[scrip] else total_oi
                    
                    passed_gate_2 = True
                    if past_avg_oi > 0:
                        rvol = total_oi / past_avg_oi
                        if rvol < 0.35: # Fails if volume drops below 35% of its recent average
                            passed_gate_2 = False
                            
                    is_liquid = bool(passed_gate_1 and passed_gate_2)
                    
                    # Update the rolling tracker with today's mass (keep last 5 days)
                    rolling_oi_history[scrip].append(total_oi)
                    if len(rolling_oi_history[scrip]) > 5:
                        rolling_oi_history[scrip].pop(0)
                    # ---------------------------------------

                strike_data = []
                for strike in all_strikes:
                    strike_data.append({
                        "strike": float(strike),
                        "call_oi": int(call_walls.get(strike, 0)),
                        "put_oi": int(put_walls.get(strike, 0))
                    })
                    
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
                        
                    expiry_payload.append({
                        "expiry_date": exp,
                        "max_pain": max_pain_strike,
                        "active_pcr": active_pcr,
                        "true_gravity": true_gravity,     
                        "stretch_points": stretch_points, 
                        "oi_std_dev": round(oi_std_dev, 2),
                        "tension_score": tension_score,
                        "is_liquid": is_liquid,             # <-- NEW
                        "strikes": strike_data
                    })
            # --- INSTITUTIONAL DELIVERY PIPELINE (CASH MARKET) ---
            delivery_pct = cash_data_dict.get(scrip, 0.0)
            # -----------------------------------------------------

            dashboard_payload[scrip]["timestamps"].append(time_label)
            dashboard_payload[scrip]["data"].append({
                "spot_price": current_spot,
                "future_price": future_price,
                "future_oi": future_oi,
                "premium": premium_discount,
                "delivery_pct": delivery_pct,  # NEW EXCEPTION METRIC
                "expiries": expiry_payload 
            })


    return dashboard_payload


import math
# Layer 2: Stateless Analytical Core for Options Forensics

def calculate_zonal_delta(t1_oi, t2_oi, time_diff_minutes=None):
    """
    Measures the velocity of Open Interest shifting within the Active Zone.
    Identifies if institutional walls are building or collapsing.
    """
    if t1_oi == 0:
        return 0.0
        
    oi_shift = t2_oi - t1_oi
    percentage_shift = round((oi_shift / t1_oi) * 100, 2)
    
    # If calculating 15-min intraday pulses, we calculate velocity (OI change per minute)
    velocity_per_min = round(oi_shift / time_diff_minutes, 2) if time_diff_minutes else None
    
    return {
        "absolute_shift": oi_shift,
        "percentage_shift": percentage_shift,
        "velocity_per_min": velocity_per_min
    }

def calculate_straddle_crush(atm_call_price, atm_put_price, historical_call_price, historical_put_price):
    """
    Tracks the combined premium decay of the At-The-Money Call and Put.
    Crucial for 15-minute intraday pulses during event days to see if sellers are crushing volatility.
    """
    current_straddle = atm_call_price + atm_put_price
    historical_straddle = historical_call_price + historical_put_price
    
    if historical_straddle == 0:
        return 0.0
        
    crush_value = historical_straddle - current_straddle
    crush_percentage = round((crush_value / historical_straddle) * 100, 2)
    
    is_crushing = crush_percentage > 0
    
    return {
        "current_combined_premium": current_straddle,
        "premium_lost": round(crush_value, 2),
        "decay_percentage": crush_percentage,
        "is_crushing": is_crushing
    }

def verify_volume_divergence(spot_change_pct, cash_volume, avg_cash_volume, option_wall_defended):
    """
    Cross-references Cash Market aggression against Options Market defense.
    Flags anomalies when a massive cash sell-off hits a Put Wall.
    """
    # Check if cash volume is unusually high (e.g., 1.5x the rolling average)
    is_high_volume = cash_volume > (avg_cash_volume * 1.5) if avg_cash_volume > 0 else False
    
    # Divergence Logic: High cash volume driving price down, but the Put Wall is NOT breaking.
    # This indicates stealth absorption (smart money buying the dip).
    absorption_divergence = is_high_volume and (spot_change_pct < -1.0) and option_wall_defended
    
    # Flush Logic: High cash volume, and the Put Wall is breaking/retreating.
    flush_divergence = is_high_volume and (spot_change_pct < -1.0) and not option_wall_defended
    
    return {
        "is_high_volume": is_high_volume,
        "absorption_detected": absorption_divergence,
        "flush_detected": flush_divergence
    }
def approximate_delta(spot, strike, is_call):
    """
    Calculates a synthetic Delta using a sigmoid curve based on Moneyness.
    Deep ITM approaches 1.0 (Call) or -1.0 (Put). ATM is exactly 0.5.
    """
    if spot == 0:
        return 0.0
        
    # Distance from ATM as a percentage
    moneyness = (spot - strike) / spot
    
    # Sigmoid multiplier (adjusts how aggressively delta shifts). 
    # k=50 means a 10% move from spot pushes delta to extreme ITM/OTM.
    k = 50 
    
    try:
        call_delta = 1 / (1 + math.exp(-k * moneyness))
    except OverflowError:
        call_delta = 0.0 if moneyness < 0 else 1.0
        
    if is_call:
        return call_delta
    else:
        return call_delta - 1.0  # Put delta is Call Delta - 1 (e.g., 0.5 - 1 = -0.5)

def calculate_itm_gravity(strikes_data, spot_price):
    """
    Calculates the Delta-Adjusted Market Maker Exposure (GEX Proxy).
    STRICT MASK APPLIED: Completely ignores OTM strikes to filter out Directional Writers.
    """
    total_call_exposure = 0.0
    total_put_exposure = 0.0
    
    for s in strikes_data:
        strike = s['strike']
        call_oi = s.get('call_oi', 0)
        put_oi = s.get('put_oi', 0)
        
        # --- THE MONEYNESS MASK ---
        
        # 1. Evaluate ITM Calls (Strike < Spot)
        if strike < spot_price:
            c_delta = approximate_delta(spot_price, strike, is_call=True)
            total_call_exposure += call_oi * c_delta
            
        # 2. Evaluate ITM Puts (Strike > Spot)
        if strike > spot_price:
            p_delta = approximate_delta(spot_price, strike, is_call=False)
            total_put_exposure += put_oi * p_delta 
            
    # Net Exposure = Call Exposure + Put Exposure (since put delta is mathematically negative)
    net_exposure = total_call_exposure + total_put_exposure
    
    return {
        "call_exposure_mass": round(total_call_exposure, 2),
        "put_exposure_mass": round(total_put_exposure, 2),
        "net_itm_gravity": round(net_exposure, 2)
    }
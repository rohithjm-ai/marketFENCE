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

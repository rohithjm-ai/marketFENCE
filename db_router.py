import psycopg2
from psycopg2.extras import execute_values

# Replace with your Supabase Connection String (Found in: Project Settings -> Database -> Connection URI)
SUPABASE_DB_URL = "postgresql://postgres.ikiekqdnjlcpxsistwxl:AtoZComputers123@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"

def get_db_connection():
    """Establishes a connection to the Supabase PostgreSQL database."""
    return psycopg2.connect(SUPABASE_DB_URL)

def upsert_options_radar(records_list):
    """
    Batch upserts parsed options records into options_radar_v2.
    
    Expected format per item in records_list:
    (scrip_symbol, expiry_date, snapshot_time, strike_price, spot_price, 
     call_oi, call_price, put_oi, put_price, cash_volume)
    """
    query = """
    INSERT INTO options_radar_v2 (
        scrip_symbol, expiry_date, snapshot_time, strike_price,
        spot_price, call_oi, call_price, put_oi, put_price, cash_volume
    ) VALUES %s
    ON CONFLICT (scrip_symbol, expiry_date, snapshot_time, strike_price) 
    DO UPDATE SET 
        spot_price = EXCLUDED.spot_price,
        call_oi = EXCLUDED.call_oi,
        call_price = EXCLUDED.call_price,
        put_oi = EXCLUDED.put_oi,
        put_price = EXCLUDED.put_price,
        cash_volume = EXCLUDED.cash_volume;
    """
    
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            # execute_values allows pushing hundreds of strikes in a single high-speed query
            execute_values(cur, query, records_list)
        conn.commit()
        print(f"Successfully upserted {len(records_list)} records into options_radar_v2.")
    except Exception as e:
        conn.rollback()
        print(f"Error during batch upsert: {e}")
        raise e
    finally:
        conn.close()
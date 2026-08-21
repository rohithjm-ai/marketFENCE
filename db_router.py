import pymysql

MYSQL_CONFIG = {
    "host": "127.0.0.1",
    "user": "root",
    "password": "",
    "database": "market_data",
    "port": 3306,
    "autocommit": True
}

def get_mysql_connection():
    return pymysql.connect(**MYSQL_CONFIG)

def upsert_options_radar(records_list):
    query = """
    INSERT INTO options_radar_v2 (
        scrip_symbol, expiry_date, snapshot_time, strike_price,
        spot_price, call_oi, call_price, put_oi, put_price, cash_volume,
        future_price, future_oi, delivery_pct
    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    ON DUPLICATE KEY UPDATE
        spot_price = VALUES(spot_price),
        call_oi = VALUES(call_oi),
        call_price = VALUES(call_price),
        put_oi = VALUES(put_oi),
        put_price = VALUES(put_price),
        cash_volume = VALUES(cash_volume),
        future_price = VALUES(future_price),
        future_oi = VALUES(future_oi),
        delivery_pct = VALUES(delivery_pct);
    """
    
    conn = get_mysql_connection()
    try:
        with conn.cursor() as cur:
            cur.executemany(query, records_list)
    finally:
        conn.close()
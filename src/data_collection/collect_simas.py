import requests
import csv
import time
import os
import json
import io
import xml.etree.ElementTree as ET

# --- KONFIGURASI ---
BASE_URL_PROFILE = "https://simas.kemenag.go.id/api/simas/wilayah/profil/masjid"
BASE_URL_MARKERS = "https://simas.kemenag.go.id/api/simas/wilayah/map/markers"
OUTPUT_FILE = "data_masjid_kemenag_lengkap.csv"

PER_PAGE = 100         # Jumlah data per halaman (lebih cepat dari 18)
DELAY = 0.5            # Jeda antar request (detik)
MAX_RETRIES = 3        # Batas percobaan ulang jika error

# Kolom output diperbarui dengan penambahan 'lat' dan 'lng'
FIELDNAMES = [
    'card', 'id', 'name', 'address', 'tipologi', 
    'provinsi_name', 'kabupaten_name', 'kecamatan_name', 'lat', 'lng', 'image'
]

def fetch_coordinates():
    """Mengambil data koordinat (lat/lng) dari endpoint markers untuk dijadikan peta referensi."""
    print("[1/2] Mengambil data koordinat (lat/lng) dari endpoint markers...")
    payload = {"tipe": "", "tipologi": "", "stattanah": "", "prov": "", "kab": "", "kec": ""}
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/xml, */*",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }
    
    coords_map = {}
    try:
        # Timeout diperpanjang karena response data marker bisa cukup besar
        response = requests.post(BASE_URL_MARKERS, json=payload, headers=headers, timeout=120)
        response.raise_for_status()
        text = response.text.strip()
        
        if not text:
            print("  [Peringatan] Response koordinat kosong.")
            return coords_map

        # 1. Coba parse sebagai JSON
        if text.startswith('[') or text.startswith('{'):
            try:
                data = json.loads(text)
                # Menyesuaikan dengan kemungkinan struktur JSON (list langsung atau ada key 'data'/'markers')
                markers = data if isinstance(data, list) else data.get('data', data.get('markers', []))
                for m in markers:
                    mid = m.get('id')
                    if mid:
                        coords_map[mid] = {
                            'lat': str(m.get('lat', '')),
                            'lng': str(m.get('lng', ''))
                        }
                print(f"  [Sukses] Berhasil mem-parse {len(coords_map)} koordinat dari format JSON.")
                return coords_map
            except json.JSONDecodeError:
                pass
                
        # 2. Coba parse sebagai XML (sesuai contoh yang Anda berikan)
        if text.startswith('<'):
            try:
                # Menggunakan iterparse untuk efisiensi memori jika file XML sangat besar
                context = ET.iterparse(io.StringIO(text), events=('end',))
                count = 0
                for event, elem in context:
                    if elem.tag == 'marker':
                        mid = elem.get('id')
                        if mid:
                            coords_map[mid] = {
                                'lat': str(elem.get('lat', '')),
                                'lng': str(elem.get('lng', ''))
                            }
                            count += 1
                        elem.clear() # Hapus elemen dari memori setelah diproses untuk hemat RAM
                print(f"  [Sukses] Berhasil mem-parse {count} koordinat dari format XML.")
                return coords_map
            except ET.ParseError as e:
                print(f"  [Gagal] Error parsing XML: {e}")
                
        print("  [Peringatan] Format response tidak dikenali (bukan JSON atau XML valid).")
        print("  Snippet response:", text[:300])
        return coords_map
        
    except Exception as e:
        print(f"  [Gagal] Tidak dapat mengambil data koordinat: {e}")
        print("  Proses akan dilanjutkan tanpa data lat/lng (kolom akan kosong).")
        return coords_map

def fetch_all_masjid(coords_map):
    """Mengambil data profil masjid secara bertahap dan menggabungkannya dengan koordinat."""
    print(f"\n[2/2] Memulai pengambilan data profil masjid. Output akan disimpan di: {OUTPUT_FILE}")
    
    file_exists = os.path.isfile(OUTPUT_FILE)
    
    with open(OUTPUT_FILE, mode='a', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        
        if not file_exists:
            writer.writeheader()
            print("  Header CSV dibuat.")

        page = 1
        total_fetched = 0
        
        while True:
            print(f"\n  [Mengambil] Halaman {page}...")
            
            params = {"page": page, "perPage": PER_PAGE}
            retries = 0
            success = False
            data_json = None
            
            while retries < MAX_RETRIES and not success:
                try:
                    response = requests.get(BASE_URL_PROFILE, params=params, timeout=15)
                    response.raise_for_status()
                    data_json = response.json()
                    success = True
                except requests.exceptions.RequestException as e:
                    retries += 1
                    print(f"    [Error] Gagal (Percobaan {retries}/{MAX_RETRIES}): {e}")
                    time.sleep(2)
            
            if not success:
                print(f"    [Gagal] Melebihi batas percobaan untuk halaman {page}. Proses dihentikan.")
                print("    Anda bisa menjalankan ulang script ini nanti. Data yang sudah tersimpan tetap aman.")
                break
                
            masjid_list = data_json.get("data", [])
            meta = data_json.get("meta", {})
            
            if not masjid_list:
                print("  [Selesai] Tidak ada data lagi pada halaman ini.")
                break
                
            for masjid in masjid_list:
                card = str(masjid.get('card', ''))
                
                # Ambil lat/lng dari peta koordinat berdasarkan 'card'
                coord_data = coords_map.get(card, {})
                lat = coord_data.get('lat', '')
                lng = coord_data.get('lng', '')
                
                row = {
                    'card': card,
                    'id': str(masjid.get('id', '')),
                    'name': str(masjid.get('name', '')),
                    'address': str(masjid.get('address', '')),
                    'tipologi': str(masjid.get('tipologi', '')),
                    'provinsi_name': str(masjid.get('provinsi_name', '')),
                    'kabupaten_name': str(masjid.get('kabupaten_name', '')),
                    'kecamatan_name': str(masjid.get('kecamatan_name', '')),
                    'lat': lat,
                    'lng': lng,
                    'image': str(masjid.get('image', ''))
                }
                writer.writerow(row)
                
            total_fetched += len(masjid_list)
            total_records = meta.get("total", "Tidak diketahui")
            total_pages = meta.get("totalPages", 1)
            
            print(f"    [Sukses] {len(masjid_list)} data diambil. Total terkumpul: {total_fetched} / {total_records}")
            
            if page >= total_pages:
                print("  [Selesai] Semua halaman telah berhasil diambil.")
                break
                
            page += 1
            time.sleep(DELAY)

    print(f"\nProses selesai! Total data tersimpan: {total_fetched} baris di file '{OUTPUT_FILE}'")

if __name__ == "__main__":
    # 1. Ambil dulu data koordinat (hanya sekali di awal untuk dijadikan referensi)
    coordinates_map = fetch_coordinates()
    
    # 2. Ambil data profil dan gabungkan dengan referensi koordinat tersebut
    fetch_all_masjid(coordinates_map)
# tam_frame_video_gui.py
# Aden E59S drone'unun Wi-Fi trafik kayitlarindan video elde eder.
# Eksik chunk iceren kareler atlaniyor, sadece tam kareler kullaniliyor.
#
# Desteklenen formatlar: .pcap, .cap, .pcapng, .json
# ffmpeg kurulu olmasi gerekiyor (MP4 ciktisi icin).
#
# Kullanim:
#   python tam_frame_video_gui.py          -> GUI acar
#   python tam_frame_video_gui.py dosya.cap cikti_klasoru [fps]  -> komut satiri

import json
import os
import sys
import struct
import subprocess
import shutil
from collections import defaultdict


# --- JPEG olusturma ---
# Drone sadece ham scan verisi gonderiyor, standart basliklar yok.
# Asagidaki fonksiyonlar ITU-T T.81 Annex K tablolarini kullanarak
# eksiksiz bir JPEG dosyasi haline getiriyor.

def _dht(table_class, table_id, counts, values):
    h = bytearray([0xFF, 0xC4])
    length = 2 + 1 + 16 + len(values)
    h.extend(length.to_bytes(2, 'big'))
    h.append((table_class << 4) | table_id)
    h.extend(counts)
    h.extend(values)
    return bytes(h)


def _dqt():
    # Annex K standart kuantizasyon tablolari
    lum = [16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55,
           14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51, 87, 80, 62,
           18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92,
           49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99]
    chr_ = [17, 18, 24, 47, 99, 99, 99, 99, 18, 21, 26, 66, 99, 99, 99, 99,
            24, 26, 56, 99, 99, 99, 99, 99, 47, 66, 99, 99, 99, 99, 99, 99] + [99] * 32
    qt = bytearray()
    qt.extend([0xFF, 0xDB, 0x00, 0x43, 0x00]); qt.extend(lum)
    qt.extend([0xFF, 0xDB, 0x00, 0x43, 0x01]); qt.extend(chr_)
    return bytes(qt)


def _sof0(width, height):
    # 4:4:4 chroma subsampling (her uc bilesenin ornekleme faktoru 1x1)
    sof = bytearray([0xFF, 0xC0, 0x00, 0x11, 0x08])
    sof.extend(height.to_bytes(2, 'big'))
    sof.extend(width.to_bytes(2, 'big'))
    sof.append(0x03)
    for i in range(3):
        sof.append(i + 1)
        sof.append(0x11)
        sof.append(0 if i == 0 else 1)
    return bytes(sof)


# Annex K Huffman tablolari
_DC_L = ([0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0], list(range(12)))
_DC_C = ([0, 3, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0], list(range(12)))
_AC_L = ([0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7D],
    [0x01,0x02,0x03,0x00,0x04,0x11,0x05,0x12,0x21,0x31,0x41,0x06,0x13,0x51,0x61,0x07,
     0x22,0x71,0x14,0x32,0x81,0x91,0xA1,0x08,0x23,0x42,0xB1,0xC1,0x15,0x52,0xD1,0xF0,
     0x24,0x33,0x62,0x72,0x82,0x09,0x0A,0x16,0x17,0x18,0x19,0x1A,0x25,0x26,0x27,0x28,
     0x29,0x2A,0x34,0x35,0x36,0x37,0x38,0x39,0x3A,0x43,0x44,0x45,0x46,0x47,0x48,0x49,
     0x4A,0x53,0x54,0x55,0x56,0x57,0x58,0x59,0x5A,0x63,0x64,0x65,0x66,0x67,0x68,0x69,
     0x6A,0x73,0x74,0x75,0x76,0x77,0x78,0x79,0x7A,0x83,0x84,0x85,0x86,0x87,0x88,0x89,
     0x8A,0x92,0x93,0x94,0x95,0x96,0x97,0x98,0x99,0x9A,0xA2,0xA3,0xA4,0xA5,0xA6,0xA7,
     0xA8,0xA9,0xAA,0xB2,0xB3,0xB4,0xB5,0xB6,0xB7,0xB8,0xB9,0xBA,0xC2,0xC3,0xC4,0xC5,
     0xC6,0xC7,0xC8,0xC9,0xCA,0xD2,0xD3,0xD4,0xD5,0xD6,0xD7,0xD8,0xD9,0xDA,0xE1,0xE2,
     0xE3,0xE4,0xE5,0xE6,0xE7,0xE8,0xE9,0xEA,0xF1,0xF2,0xF3,0xF4,0xF5,0xF6,0xF7,0xF8,
     0xF9,0xFA])
_AC_C = ([0, 2, 1, 2, 4, 4, 3, 4, 7, 5, 4, 4, 0, 1, 2, 0x77],
    [0x00,0x01,0x02,0x03,0x11,0x04,0x05,0x21,0x31,0x06,0x12,0x41,0x51,0x07,0x61,0x71,
     0x13,0x22,0x32,0x81,0x08,0x14,0x42,0x91,0xA1,0xB1,0xC1,0x09,0x23,0x33,0x52,0xF0,
     0x15,0x62,0x72,0xD1,0x0A,0x16,0x24,0x34,0xE1,0x25,0xF1,0x17,0x18,0x19,0x1A,0x26,
     0x27,0x28,0x29,0x2A,0x35,0x36,0x37,0x38,0x39,0x3A,0x43,0x44,0x45,0x46,0x47,0x48,
     0x49,0x4A,0x53,0x54,0x55,0x56,0x57,0x58,0x59,0x5A,0x63,0x64,0x65,0x66,0x67,0x68,
     0x69,0x6A,0x73,0x74,0x75,0x76,0x77,0x78,0x79,0x7A,0x82,0x83,0x84,0x85,0x86,0x87,
     0x88,0x89,0x8A,0x92,0x93,0x94,0x95,0x96,0x97,0x98,0x99,0x9A,0xA2,0xA3,0xA4,0xA5,
     0xA6,0xA7,0xA8,0xA9,0xAA,0xB2,0xB3,0xB4,0xB5,0xB6,0xB7,0xB8,0xB9,0xBA,0xC2,0xC3,
     0xC4,0xC5,0xC6,0xC7,0xC8,0xC9,0xCA,0xD2,0xD3,0xD4,0xD5,0xD6,0xD7,0xD8,0xD9,0xDA,
     0xE2,0xE3,0xE4,0xE5,0xE6,0xE7,0xE8,0xE9,0xEA,0xF2,0xF3,0xF4,0xF5,0xF6,0xF7,0xF8,
     0xF9,0xFA])

_SOS = bytes([0xFF, 0xDA, 0x00, 0x0C, 0x03,
              0x01, 0x00, 0x02, 0x11, 0x03, 0x11, 0x00, 0x3F, 0x00])


def jpeg_olustur(scan_data, width=1280, height=720):
    out = bytearray()
    out.extend([0xFF, 0xD8])          # SOI
    out.extend(_dqt())                # kuantizasyon tablolari
    out.extend(_sof0(width, height))  # cozunurluk ve renk bilgisi
    out.extend(_dht(0, 0, *_DC_L))    # DC luma Huffman
    out.extend(_dht(0, 1, *_DC_C))    # DC chroma Huffman
    out.extend(_dht(1, 0, *_AC_L))    # AC luma Huffman
    out.extend(_dht(1, 1, *_AC_C))    # AC chroma Huffman
    out.extend(_SOS)                  # tarama baslangici
    out.extend(scan_data)             # drone'dan gelen ham veri
    out.extend([0xFF, 0xD9])          # EOI
    return bytes(out)


# --- Link-layer parser'lari ---
# Monitor moddaki yakalamada paketler 802.11 veya Radiotap cercevesi icerisinde
# geliyor. Asagidaki fonksiyonlar link-layer'i soyup IP payload'ina ulasiyorlar.

LINKTYPE_ETHERNET        = 1
LINKTYPE_IEEE802_11      = 105
LINKTYPE_IEEE802_11_RADIOTAP = 127


def _parse_802_11(data):
    if len(data) < 24:
        return None
    fc = struct.unpack('<H', data[0:2])[0]
    if ((fc >> 2) & 0x3) != 2:  # sadece data frame'leri ilgilendirir
        return None
    qos = ((fc >> 4) & 0xF) & 0x8
    hlen = 24 + (2 if qos else 0)
    if len(data) < hlen + 8:
        return None
    llc = data[hlen:hlen+8]
    if llc[:3] != b'\xaa\xaa\x03':
        return None
    if struct.unpack('>H', llc[6:8])[0] != 0x0800:  # sadece IPv4
        return None
    return data[hlen+8:]


def _parse_ethernet(data):
    if len(data) < 14:
        return None
    if struct.unpack('>H', data[12:14])[0] != 0x0800:
        return None
    return data[14:]


def _parse_radiotap(data):
    if len(data) < 8:
        return None
    rt_len = struct.unpack('<H', data[2:4])[0]
    if rt_len > len(data):
        return None
    return data[rt_len:]


def _parse_ip_udp(data):
    if len(data) < 20 or data[9] != 17:  # protokol 17 = UDP
        return None
    ihl = (data[0] & 0xF) * 4
    if len(data) < ihl + 8:
        return None
    _, _, ulen, _ = struct.unpack('>HHHH', data[ihl:ihl+8])
    return data[ihl+8:ihl+ulen]


def _udp_payload_from_link_data(data, linktype):
    if linktype == LINKTYPE_ETHERNET:
        ip_data = _parse_ethernet(data)
    elif linktype == LINKTYPE_IEEE802_11:
        ip_data = _parse_802_11(data)
    elif linktype == LINKTYPE_IEEE802_11_RADIOTAP:
        ieee = _parse_radiotap(data)
        if ieee is None:
            return None
        ip_data = _parse_802_11(ieee)
    else:
        return None
    if ip_data is None:
        return None
    return _parse_ip_udp(ip_data)


# --- PCAP parser ---

def pcap_paketleri_oku(pcap_path):
    with open(pcap_path, 'rb') as f:
        magic = f.read(4)
        if magic == b'\xd4\xc3\xb2\xa1':
            endian = '<'
        elif magic == b'\xa1\xb2\xc3\xd4':
            endian = '>'
        else:
            raise ValueError(f"Gecersiz PCAP magic: {magic.hex()}")

        f.seek(20)
        linktype = struct.unpack(endian + 'I', f.read(4))[0]

        while True:
            rec_hdr = f.read(16)
            if len(rec_hdr) < 16:
                break
            _, _, incl_len, _ = struct.unpack(endian + 'IIII', rec_hdr)
            data = f.read(incl_len)
            if len(data) < incl_len:
                break
            payload = _udp_payload_from_link_data(data, linktype)
            if payload and len(payload) >= 56 and payload[0] == 0x93:
                yield payload


# --- PCAPNG parser ---
# PCAPNG blok tabanli bir format. Uc blok tipini isliyoruz:
# SHB (bolum basligi), IDB (arayuz tanimi), EPB (paket verisi).

def pcapng_paketleri_oku(pcapng_path):
    with open(pcapng_path, 'rb') as f:
        shb_type = f.read(4)
        if shb_type != b'\x0a\x0d\x0d\x0a':
            raise ValueError(f"Gecersiz PCAPNG SHB: {shb_type.hex()}")

        f.seek(0)
        interfaces = []

        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            block_type = struct.unpack('<I', hdr[0:4])[0]
            block_len  = struct.unpack('<I', hdr[4:8])[0]
            if block_len < 12:
                break

            body = f.read(block_len - 12)
            f.read(4)  # blok sonu uzunluk tekrari

            if block_type == 0x00000001:
                # IDB: arayuz link-layer tipini kaydet
                if len(body) >= 2:
                    interfaces.append(struct.unpack('<H', body[0:2])[0])

            elif block_type == 0x00000006:
                # EPB: asil paket verisi
                if len(body) < 20:
                    continue
                iface_id    = struct.unpack('<I', body[0:4])[0]
                captured_len = struct.unpack('<I', body[12:16])[0]
                if 20 + captured_len > len(body):
                    continue
                pkt = body[20:20 + captured_len]
                lt  = interfaces[iface_id] if iface_id < len(interfaces) else 1
                payload = _udp_payload_from_link_data(pkt, lt)
                if payload and len(payload) >= 56 and payload[0] == 0x93:
                    yield payload

            elif block_type == 0x00000003:
                # SPB: eski basit paket bloku
                if len(body) < 4:
                    continue
                orig_len = struct.unpack('<I', body[0:4])[0]
                pkt = body[4:4 + orig_len]
                lt  = interfaces[0] if interfaces else 1
                payload = _udp_payload_from_link_data(pkt, lt)
                if payload and len(payload) >= 56 and payload[0] == 0x93:
                    yield payload


# --- JSON parser ---
# Wireshark'tan "File -> Export Packet Dissections -> As JSON" ile alinan dosyalar.

def json_paketleri_oku(json_path):
    with open(json_path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    for pkt in data:
        raw = pkt.get('_source', {}).get('layers', {}).get('data', {}).get('data.data', '')
        if not raw:
            continue
        try:
            payload = bytes(int(x, 16) for x in raw.split(':'))
        except ValueError:
            continue
        if len(payload) >= 56 and payload[0] == 0x93:
            yield payload


# --- Format tespiti ---
# Uzantiya degil, dosyanin ilk baytlarina bakiyoruz.

def paket_kaynagi_olustur(giris_dosyasi):
    with open(giris_dosyasi, 'rb') as f:
        magic = f.read(4)

    if magic == b'\x0a\x0d\x0d\x0a':
        return pcapng_paketleri_oku(giris_dosyasi), 'PCAPNG'
    elif magic in (b'\xd4\xc3\xb2\xa1', b'\xa1\xb2\xc3\xd4'):
        return pcap_paketleri_oku(giris_dosyasi), 'PCAP'
    elif magic[:1] in (b'[', b'{'):
        return json_paketleri_oku(giris_dosyasi), 'JSON'
    else:
        # Son care olarak uzantiya bak
        ext = os.path.splitext(giris_dosyasi)[1].lower()
        if ext == '.json':
            return json_paketleri_oku(giris_dosyasi), 'JSON'
        elif ext in ('.pcap', '.cap'):
            return pcap_paketleri_oku(giris_dosyasi), 'PCAP'
        elif ext == '.pcapng':
            return pcapng_paketleri_oku(giris_dosyasi), 'PCAPNG'
        else:
            raise ValueError(f"Taninamayan format: {magic.hex()}, uzanti: {ext}")


# --- Ana isleme fonksiyonu ---

def tam_video_olustur(giris_dosyasi, cikis_klasoru, fps=10, sadece_tam=True,
                      progress_callback=None, log_callback=None):
    def _log(msg):
        if log_callback:
            log_callback(msg)
        else:
            print(msg)

    os.makedirs(cikis_klasoru, exist_ok=True)
    frames_dir = os.path.join(cikis_klasoru, 'frames')
    os.makedirs(frames_dir, exist_ok=True)

    try:
        paket_kaynagi, format_adi = paket_kaynagi_olustur(giris_dosyasi)
    except Exception as e:
        _log(f"Dosya okuma hatasi: {e}")
        return None

    _log(f"Format: {format_adi}")
    _log(f"Dosya: {giris_dosyasi}")
    _log("Paketler isleniyor...")

    frames = defaultdict(dict)
    frame_meta = {}
    paket_sayisi = 0
    bozuk_paket  = 0

    for payload in paket_kaynagi:
        paket_sayisi += 1
        try:
            frame_id      = int.from_bytes(payload[8:16], 'little')
            chunk_no      = int.from_bytes(payload[32:36], 'little')
            toplam_chunk  = int.from_bytes(payload[36:40], 'little')
            width         = int.from_bytes(payload[44:46], 'little')
            height        = int.from_bytes(payload[46:48], 'little')

            # Bozuk paket filtreleri
            if toplam_chunk == 0 or toplam_chunk > 1000:
                bozuk_paket += 1
                continue
            if width not in (1280, 1920, 640):
                bozuk_paket += 1
                continue
            if height not in (720, 1080, 360):
                bozuk_paket += 1
                continue
            if chunk_no >= toplam_chunk:
                bozuk_paket += 1
                continue

            frames[frame_id][chunk_no] = payload[56:]
            frame_meta[frame_id] = {'toplam': toplam_chunk, 'w': width, 'h': height}

        except Exception:
            bozuk_paket += 1
            continue

    _log(f"{paket_sayisi:,} video paketi islendi ({bozuk_paket} bozuk paket atildi)")
    _log(f"{len(frames):,} farkli frame bulundu")

    if not frames:
        _log("Dosyada video paketi bulunamadi.")
        return None

    tam_sayi  = 0
    eksik_sayi = 0
    out_idx   = 0
    toplam    = len(frames)

    for i, fid in enumerate(sorted(frames.keys())):
        if progress_callback:
            progress_callback(i / toplam)

        chunks  = frames[fid]
        meta    = frame_meta[fid]
        beklenen = meta['toplam']

        if len(chunks) != beklenen:
            eksik_sayi += 1
            if sadece_tam:
                continue
            # Eksik chunk'larin yerini bos birak
            scan = b''.join(chunks.get(j, b'') for j in range(beklenen))
        else:
            scan = b''.join(chunks[j] for j in range(beklenen))
            tam_sayi += 1

        if not scan:
            continue

        jpeg = jpeg_olustur(scan, meta['w'], meta['h'])
        fname = os.path.join(frames_dir, f'frame_{out_idx:06d}.jpg')
        with open(fname, 'wb') as f:
            f.write(jpeg)
        out_idx += 1

    if progress_callback:
        progress_callback(1.0)

    _log(f"{out_idx:,} frame kaydedildi (tam: {tam_sayi:,}, eksik: {eksik_sayi:,})")

    if out_idx == 0:
        _log("Hic frame olusturulamadi.")
        return None

    if not shutil.which('ffmpeg'):
        _log("ffmpeg bulunamadi, sadece JPEG kareler kaydedildi.")
        return frames_dir

    output_mp4 = os.path.join(cikis_klasoru, 'video.mp4')
    _log(f"Video olusturuluyor ({fps} FPS)...")

    cmd = [
        'ffmpeg', '-y',
        '-framerate', str(fps),
        '-i', os.path.join(frames_dir, 'frame_%06d.jpg'),
        '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '20',
        output_mp4
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode == 0:
        boyut_mb = os.path.getsize(output_mp4) / 1024 / 1024
        sure     = out_idx / fps
        _log(f"Video tamamlandi: {output_mp4}")
        _log(f"Boyut: {boyut_mb:.1f} MB | Sure: {sure:.1f} sn | Kare: {out_idx}")
        return output_mp4
    else:
        _log(f"ffmpeg hatasi:\n{result.stderr[-300:]}")
        return None


# --- GUI ---

def gui_baslat():
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    import threading

    root = tk.Tk()
    root.title("Drone Decoder")
    root.geometry("780x560")
    root.minsize(640, 480)

    main = ttk.Frame(root, padding=12)
    main.pack(fill='both', expand=True)
    main.columnconfigure(1, weight=1)

    # Giris dosyasi secimi
    ttk.Label(main, text="Giris Dosyasi:").grid(row=0, column=0, sticky='w', pady=4)
    giris_var = tk.StringVar()
    ttk.Entry(main, textvariable=giris_var).grid(row=0, column=1, sticky='ew', padx=6)

    def giris_sec():
        f = filedialog.askopenfilename(
            title="Trafik dosyasini sec",
            filetypes=[
                ("Desteklenen formatlar", "*.pcap *.cap *.pcapng *.json"),
                ("PCAP",  "*.pcap *.cap"),
                ("PCAPNG","*.pcapng"),
                ("JSON",  "*.json"),
                ("Hepsi", "*.*"),
            ])
        if f:
            giris_var.set(f)
            if not cikis_var.get():
                base = os.path.splitext(os.path.basename(f))[0]
                cikis_var.set(os.path.join(os.path.dirname(f), f"{base}_cikti"))

    ttk.Button(main, text="Gozat...", command=giris_sec).grid(row=0, column=2, padx=4)

    # Cikis klasoru secimi
    ttk.Label(main, text="Cikis Klasoru:").grid(row=1, column=0, sticky='w', pady=4)
    cikis_var = tk.StringVar()
    ttk.Entry(main, textvariable=cikis_var).grid(row=1, column=1, sticky='ew', padx=6)

    def cikis_sec():
        d = filedialog.askdirectory(title="Cikis klasorunu sec")
        if d:
            cikis_var.set(d)

    ttk.Button(main, text="Gozat...", command=cikis_sec).grid(row=1, column=2, padx=4)

    # Ayarlar
    ayar_frame = ttk.LabelFrame(main, text="Ayarlar", padding=10)
    ayar_frame.grid(row=2, column=0, columnspan=3, sticky='ew', pady=10)
    ayar_frame.columnconfigure(1, weight=1)

    ttk.Label(ayar_frame, text="FPS:").grid(row=0, column=0, sticky='w')
    fps_var = tk.IntVar(value=10)
    ttk.Spinbox(ayar_frame, from_=1, to=60, textvariable=fps_var,
                width=8).grid(row=0, column=1, sticky='w', padx=8)
    ttk.Label(ayar_frame, text="(gercek FPS = tam_frame / kayit_suresi)",
              foreground='gray').grid(row=0, column=2, sticky='w')

    sadece_tam_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(ayar_frame, text="Sadece tam frame'leri kullan",
                    variable=sadece_tam_var).grid(row=1, column=0,
                                                   columnspan=3, sticky='w', pady=4)

    # Log ve ilerleme
    log_frame = ttk.LabelFrame(main, text="Cikti", padding=8)
    log_frame.grid(row=3, column=0, columnspan=3, sticky='nsew', pady=6)
    main.rowconfigure(3, weight=1)
    log_frame.columnconfigure(0, weight=1)
    log_frame.rowconfigure(0, weight=1)

    log_text = tk.Text(log_frame, height=14, wrap='word', font=('Consolas', 9))
    log_text.grid(row=0, column=0, sticky='nsew')
    log_scroll = ttk.Scrollbar(log_frame, command=log_text.yview)
    log_scroll.grid(row=0, column=1, sticky='ns')
    log_text.config(yscrollcommand=log_scroll.set)

    progress = ttk.Progressbar(log_frame, mode='determinate')
    progress.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(8, 0))

    def log_ekle(msg):
        log_text.insert('end', msg + '\n')
        log_text.see('end')
        root.update_idletasks()

    def progress_set(deger):
        progress['value'] = deger * 100
        root.update_idletasks()

    # Butonlar
    btn_frame = ttk.Frame(main)
    btn_frame.grid(row=4, column=0, columnspan=3, pady=8)

    calistir_btn = None
    aktif = [False]

    def islem_baslat():
        if aktif[0]:
            return
        if not giris_var.get():
            messagebox.showerror("Hata", "Giris dosyasi secilmedi.")
            return
        if not cikis_var.get():
            messagebox.showerror("Hata", "Cikis klasoru secilmedi.")
            return
        if not os.path.exists(giris_var.get()):
            messagebox.showerror("Hata", f"Dosya bulunamadi:\n{giris_var.get()}")
            return

        aktif[0] = True
        calistir_btn.config(state='disabled', text="Isleniyor...")
        log_text.delete('1.0', 'end')
        progress['value'] = 0

        def worker():
            try:
                sonuc = tam_video_olustur(
                    giris_var.get(),
                    cikis_var.get(),
                    fps=fps_var.get(),
                    sadece_tam=sadece_tam_var.get(),
                    progress_callback=progress_set,
                    log_callback=log_ekle
                )
                if sonuc:
                    log_ekle("\nIslem tamamlandi.")
            except Exception as e:
                log_ekle(f"\nHata: {e}")
            finally:
                aktif[0] = False
                calistir_btn.config(state='normal', text="Video Olustur")

        threading.Thread(target=worker, daemon=True).start()

    def cikti_klasorunu_ac():
        d = cikis_var.get()
        if not d or not os.path.exists(d):
            messagebox.showinfo("Bilgi", "Cikis klasoru henuz olusturulmadi.")
            return
        if sys.platform.startswith('win'):
            os.startfile(d)
        elif sys.platform == 'darwin':
            subprocess.Popen(['open', d])
        else:
            subprocess.Popen(['xdg-open', d])

    calistir_btn = ttk.Button(btn_frame, text="Video Olustur",
                              command=islem_baslat, width=18)
    calistir_btn.pack(side='left', padx=4)

    ttk.Button(btn_frame, text="Cikis Klasorunu Ac",
               command=cikti_klasorunu_ac, width=20).pack(side='left', padx=4)

    ttk.Button(btn_frame, text="Cikis",
               command=root.destroy, width=12).pack(side='left', padx=4)

    log_ekle("Giris dosyasini sec (.pcap / .cap / .pcapng / .json)")
    log_ekle("FPS degerini ayarla, sonra Video Olustur'a bas.")

    root.mainloop()


# --- Komut satiri ---

def cli_main():
    args = sys.argv[1:]

    if '--gui' in args or '-g' in args or len(args) == 0:
        try:
            gui_baslat()
        except ImportError as e:
            print(f"GUI baslatılamadi: {e}")
            print("Kullanim: python tam_frame_video_gui.py <dosya> <cikti_klasoru> [fps]")
            sys.exit(1)
        return

    if len(args) < 2:
        print("Kullanim: python tam_frame_video_gui.py <dosya> <cikti_klasoru> [fps]")
        sys.exit(1)

    giris = args[0]
    cikis = args[1]
    fps   = int(args[2]) if len(args) > 2 else 10

    if not os.path.exists(giris):
        print(f"Dosya bulunamadi: {giris}")
        sys.exit(1)

    tam_video_olustur(giris, cikis, fps=fps)


if __name__ == '__main__':
    cli_main()
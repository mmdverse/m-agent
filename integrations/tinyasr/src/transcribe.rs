//! Minimal CLI: transcribe a WAV file with tinyasr (full-context pass).
//!
//! Usage: transcribe <model.tzf> <silero_vad.onnx> <audio.wav> [lang] [beam]
//! Reads any PCM WAV (8/16/24/32-bit int or 32-bit float, any rate/channels),
//! mixes down to mono, resamples linearly to 16 kHz, prints the transcript.
use std::f32::consts::PI;
use std::time::Instant;

fn die(msg: &str) -> ! {
    eprintln!("error: {msg}");
    std::process::exit(1);
}

/// Parse a RIFF/WAVE file into (samples f32, sample_rate, channels).
fn read_wav(path: &str) -> (Vec<f32>, u32, u16) {
    let bytes = std::fs::read(path).unwrap_or_else(|e| die(&format!("read {path}: {e}")));
    if &bytes[0..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        die("not a RIFF/WAVE file");
    }
    let (mut fmt, mut data): (Option<&[u8]>, Option<&[u8]>) = (None, None);
    let mut off = 12usize;
    while off + 8 <= bytes.len() {
        let id = &bytes[off..off + 4];
        let n = u32::from_le_bytes(bytes[off + 4..off + 8].try_into().unwrap()) as usize;
        let body = bytes.get(off + 8..off + 8 + n).unwrap_or_else(|| die("truncated chunk"));
        match id {
            b"fmt " => fmt = Some(body),
            b"data" => data = Some(body),
            _ => {}
        }
        off += 8 + n + (n & 1);
    }
    let fmt = fmt.unwrap_or_else(|| die("no fmt chunk"));
    let format = u16::from_le_bytes(fmt[0..2].try_into().unwrap());
    let channels = u16::from_le_bytes(fmt[2..4].try_into().unwrap());
    let rate = u32::from_le_bytes(fmt[4..8].try_into().unwrap());
    let bits = u16::from_le_bytes(fmt[14..16].try_into().unwrap());
    let data = data.unwrap_or_else(|| die("no data chunk"));
    let samples: Vec<f32> = match (format, bits) {
        (1, 16) => data.chunks_exact(2).map(|c| i16::from_le_bytes(c.try_into().unwrap()) as f32 / 32768.0).collect(),
        (1, 8) => data.iter().map(|&b| (b as i16 - 128) as f32 / 128.0).collect(),
        (1, 24) => data.chunks_exact(3).map(|c| {
            let v = (c[0] as i32) | ((c[1] as i32) << 8) | ((c[2] as i8 as i32) << 16);
            v as f32 / 8388608.0
        }).collect(),
        (1, 32) => data.chunks_exact(4).map(|c| i32::from_le_bytes(c.try_into().unwrap()) as f32 / 2147483648.0).collect(),
        (3, 32) => data.chunks_exact(4).map(|c| f32::from_le_bytes(c.try_into().unwrap())).collect(),
        _ => die(&format!("unsupported WAV format {format} with {bits} bits")),
    };
    (samples, rate, channels)
}

/// Mix down to mono and linearly resample to 16 kHz.
fn to_16k_mono(samples: &[f32], rate: u32, channels: u16) -> Vec<f32> {
    let ch = channels.max(1) as usize;
    let mono: Vec<f32> = if ch == 1 {
        samples.to_vec()
    } else {
        samples.chunks_exact(ch).map(|c| c.iter().sum::<f32>() / ch as f32).collect()
    };
    if rate == 16000 {
        return mono;
    }
    let from = mono.len() as f64;
    let to = ((from as f64) * 16000.0 / rate as f64).round() as usize;
    (0..to).map(|i| {
        let x = i as f64 * (from - 1.0) / (to.max(2) - 1) as f64;
        let i0 = (x.floor() as usize).min(mono.len() - 1);
        let i1 = (i0 + 1).min(mono.len() - 1);
        let t = (x - x.floor()) as f32;
        mono[i0] * (1.0 - t) + mono[i1] * t
    }).collect()
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 5 {
        die("usage: transcribe <model.tzf> <vad.onnx> <audio.wav> <lang> [beam]");
    }
    let (asr, vad, wav, lang) = (&args[1], &args[2], &args[3], args[4].clone());
    let beam: usize = args.get(5).map(|s| s.parse().unwrap_or(4)).unwrap_or(4);

    let (samples, rate, channels) = read_wav(wav);
    let pcm = to_16k_mono(&samples, rate, channels);
    println!("# wav: {rate} Hz x {channels} ch -> {} samples @16 kHz ({:.2}s)", pcm.len(), pcm.len() as f32 / 16000.0);

    let t_load = Instant::now();
    let mut models = tinyasr::Models::load_file(asr, vad).unwrap_or_else(|e| die(&format!("load models: {e}")));
    models.set_threads(4);
    println!("# models loaded in {:.2}s ({:?} langs)", t_load.elapsed().as_secs_f32(), models.langs());

    let t0 = Instant::now();
    let mut tr = tinyasr::Transcription::new(&models, &lang, beam).unwrap_or_else(|e| die(&format!("session: {e}")));
    const CHUNK: usize = 16000; // 1 s pushes, like a real app would stream
    for piece in pcm.chunks(CHUNK) {
        tr.push(piece);
    }
    tr.finish();
    let mut words = 0usize;
    for ws in &mut tr {
        words += ws.len();
        for w in &ws {
            print!("{} ", w.text);
        }
    }
    let secs = t0.elapsed().as_secs_f32();
    println!();
    println!("# decoded {words} words in {secs:.2}s -> {:.0}x realtime, beam={beam}", (pcm.len() as f32 / 16000.0) / secs.max(0.001));
}

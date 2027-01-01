//! Streaming CLI: live dictation protocol for m-agent.
//!
//! stdin protocol (all little-endian):
//!   [u32 n][n bytes i16le PCM @16 kHz mono]  — feed audio; `n == 0` means flush
//!   [u32 0xFFFFFFFE]                          — reset: drop the session, start a fresh one
//!                                               (models stay loaded; the next press of a
//!                                               hold-to-talk button begins clean)
//! EOF (input closed) — end of audio, final decode.
//!
//! After every fed message and flush, exactly ONE JSON line is printed:
//!   {"committed": "...", "partial": "...", "final": false}
//! and at EOF:
//!   {"committed": "...", "partial": "", "final": true, "words": N, "seconds": X, "rtf": Y}
//! `committed` = final words of closed sentences; `partial` = the open sentence
//! growing live (Telegram-style). Fatal errors go to stderr with exit code 1.
use std::io::{Read, Write};

fn json_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 8);
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out
}

fn join(words: &[tinyasr::Word]) -> String {
    let mut s = String::new();
    for w in words {
        if !w.join && !s.is_empty() {
            s.push(' ');
        }
        s.push_str(&w.text);
    }
    s
}

fn read_exact(rd: &mut impl Read, buf: &mut [u8], n: usize) -> Option<()> {
    debug_assert_eq!(buf.len(), n);
    rd.read_exact(buf).ok()
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 4 {
        eprintln!("usage: transcribe-stream <model.tzf> <vad.onnx> <lang> [beam] [threads]");
        std::process::exit(1);
    }
    let (asr, vad, lang) = (&args[1], &args[2], args[3].clone());
    let beam: usize = args.get(4).map(|s| s.parse().unwrap_or(4)).unwrap_or(4);
    let threads: usize = args.get(5).map(|s| s.parse().unwrap_or(4)).unwrap_or(4);

    let mut models = match tinyasr::Models::load_file(asr, vad) {
        Ok(m) => m,
        Err(e) => { eprintln!("error: load models: {e}"); std::process::exit(1); }
    };
    models.set_threads(threads);

    let mut committed: Vec<tinyasr::Word> = Vec::new();
    let mut partial: Vec<tinyasr::Word> = Vec::new();   // open sentence, grows live
    let mut final_words: Vec<tinyasr::Word> = Vec::new();
    let t0 = std::time::Instant::now();
    let mut fed_samples: usize = 0;

    // (re)create the recognizer session; `reset` keeps the models resident so the
    // next hold-to-talk press starts decoding instantly.
    let mk_opts = || tinyasr::Options { beam, ..Default::default() };
    let mut session = match tinyasr::Session::new(&models, &lang, mk_opts()) {
        Ok(s) => s,
        Err(e) => { eprintln!("error: session: {e}"); std::process::exit(1); }
    };

    let emit = |committed: &[tinyasr::Word], partial: &[tinyasr::Word], extra: &str| {
        let line = format!(
            "{{\"committed\":\"{}\",\"partial\":\"{}\"{}}}\n",
            json_escape(&join(committed)),
            json_escape(&join(partial)),
            extra
        );
        let _ = std::io::stdout().write_all(line.as_bytes());
        let _ = std::io::stdout().flush();
    };

    let mut stdin = std::io::stdin().lock();
    let mut hdr = [0u8; 4];
    let mut pcm = Vec::new();
    loop {
        match read_exact(&mut stdin, &mut hdr, 4) {
            None => break,                      // EOF → finish below
            Some(()) => {}
        }
        let n = u32::from_le_bytes(hdr) as usize;
        if n == 0 {
            // flush: report current state without new audio
            emit(&committed, &partial, ",\"final\":false");
            continue;
        }
        if n == 0xFFFF_FFFE {
            // reset: fresh session, models stay loaded — a new dictation press begins
            session = match tinyasr::Session::new(&models, &lang, mk_opts()) {
                Ok(s) => s,
                Err(e) => { eprintln!("error: session: {e}"); std::process::exit(1); }
            };
            committed.clear();
            partial.clear();
            let line = format!("{{\"committed\":\"\",\"partial\":\"\",\"final\":false,\"reset\":true}}\n");
            let _ = std::io::stdout().write_all(line.as_bytes());
            let _ = std::io::stdout().flush();
            continue;
        }
        pcm.clear();
        pcm.resize(n, 0);
        if stdin.read_exact(&mut pcm).is_err() {
            eprintln!("error: truncated PCM chunk");
            std::process::exit(1);
        }
        fed_samples += n / 2;
        let samples: Vec<f32> = pcm
            .chunks_exact(2)
            .map(|c| i16::from_le_bytes([c[0], c[1]]) as f32 / 32768.0)
            .collect();
        for ev in session.push(&samples) {
            match ev {
                tinyasr::Event::Commit(ws) => {
                    committed.extend(ws);
                    partial.clear(); // sentence closed; a new one starts open
                }
                tinyasr::Event::Replace(ws) => {
                    // tinypar reformat of committed words — replace wholesale
                    committed = ws;
                }
                tinyasr::Event::Partial { open, tail } => {
                    partial = open;
                    partial.extend(tail);
                }
                tinyasr::Event::Eou { .. } => {}
            }
        }
        emit(&committed, &partial, ",\"final\":false");
    }
    for ev in session.finish() {
        if let tinyasr::Event::Commit(ws) | tinyasr::Event::Replace(ws) = ev {
            final_words = ws;
        }
    }
    let secs = fed_samples as f32 / 16000.0;
    let rtf = if secs > 0.0 { secs / t0.elapsed().as_secs_f32().max(0.001) } else { 0.0 };
    emit(
        &final_words,
        &[],
        &format!(
            ",\"final\":true,\"words\":{},\"seconds\":{:.2},\"rtf\":{:.0}",
            final_words.len(),
            secs,
            rtf
        ),
    );
}

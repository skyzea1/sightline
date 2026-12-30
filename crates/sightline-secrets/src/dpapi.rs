use anyhow::{Result, ensure};
use base64::{Engine, engine::general_purpose::STANDARD};
use windows::{
    Win32::{
        Foundation::{HLOCAL, LocalFree},
        Security::Cryptography::*,
    },
    core::w,
};

const PRIMARY: &[u8] = b"Sightline-API-Vault-v1";
const LEGACY: &[u8] = b"ZeroDive-API-Vault-v1";

fn blob(bytes: &[u8]) -> Result<CRYPT_INTEGER_BLOB> {
    Ok(CRYPT_INTEGER_BLOB {
        cbData: bytes.len().try_into()?,
        pbData: bytes.as_ptr().cast_mut(),
    })
}

fn transform(data: &[u8], entropy: &[u8], encrypt: bool) -> Result<Vec<u8>> {
    let input = blob(data)?;
    let extra = blob(entropy)?;
    let mut out = CRYPT_INTEGER_BLOB::default();
    // DPAPI reads both borrowed inputs synchronously. It owns the output
    // allocation until we release it with LocalFree (including empty values).
    unsafe {
        if encrypt {
            CryptProtectData(
                &input,
                w!("Sightline API Key"),
                Some(&extra),
                None,
                None,
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out,
            )?;
        } else {
            CryptUnprotectData(
                &input,
                None,
                Some(&extra),
                None,
                None,
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out,
            )?;
        }
        if out.pbData.is_null() {
            ensure!(out.cbData == 0, "missing DPAPI result");
            return Ok(vec![]);
        }
        let bytes = std::slice::from_raw_parts_mut(out.pbData, out.cbData as usize);
        let result = bytes.to_vec();
        for byte in bytes {
            std::ptr::write_volatile(byte, 0);
        }
        let _ = LocalFree(Some(HLOCAL(out.pbData.cast())));
        Ok(result)
    }
}

pub fn protect(value: &str) -> Result<String> {
    Ok(format!(
        "dpapi:{}",
        STANDARD.encode(transform(value.as_bytes(), PRIMARY, true)?)
    ))
}

pub(crate) fn decode(token: &str) -> Result<(String, bool)> {
    let Some(encoded) = token.strip_prefix("dpapi:") else {
        let text = match token.strip_prefix("vault600:") {
            Some(s) => String::from_utf8(STANDARD.decode(s)?)?,
            None => token.to_owned(),
        };
        return Ok((text, true));
    };
    let data = STANDARD.decode(encoded)?;
    match transform(&data, PRIMARY, false) {
        Ok(bytes) => Ok((String::from_utf8(bytes)?, false)),
        Err(_) => Ok((String::from_utf8(transform(&data, LEGACY, false)?)?, true)),
    }
}

pub fn unprotect(token: &str) -> Result<String> {
    Ok(decode(token)?.0)
}

#[test]
fn windows_round_trip_and_fallback() -> Result<()> {
    for s in ["abc", "鍵🔑\nü"] {
        let token = protect(s)?;
        assert!(token.starts_with("dpapi:"));
        assert_eq!(unprotect(&token)?, s);
        let old = format!(
            "dpapi:{}",
            STANDARD.encode(transform(s.as_bytes(), LEGACY, true)?)
        );
        assert_eq!(decode(&old)?, (s.to_owned(), true));
    }
    assert!(unprotect("dpapi:AQID").is_err());
    Ok(())
}

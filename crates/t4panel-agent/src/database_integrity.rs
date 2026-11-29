use sha2::{Digest, Sha256};

pub(crate) const MAX_ROWS: usize = 10_000;
const FOOTER: &str = "-- t4panel-end rows=";

pub(crate) fn seal(body: &str, rows: usize) -> String {
    format!(
        "{body}{FOOTER}{rows} sha256={:x}\n",
        Sha256::digest(body.as_bytes())
    )
}

pub(crate) fn verify(sql: &str) -> Option<(&str, usize)> {
    let without_newline = sql.strip_suffix('\n')?;
    let (body, footer) = without_newline.rsplit_once('\n')?;
    let body = &sql[..body.len() + 1];
    let (count, digest) = footer.strip_prefix(FOOTER)?.split_once(" sha256=")?;
    if count.is_empty()
        || (count.len() > 1 && count.starts_with('0'))
        || !count.bytes().all(|b| b.is_ascii_digit())
    {
        return None;
    }
    let count: usize = count.parse().ok()?;
    if count > MAX_ROWS
        || digest.len() != 64
        || digest != format!("{:x}", Sha256::digest(body.as_bytes()))
    {
        return None;
    }
    Some((body, count))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_truncation_tampering_and_trailing_content() {
        let good = seal("header\ncontent\n", 1);
        assert_eq!(verify(&good), Some(("header\ncontent\n", 1)));
        assert!(verify(&good.replace("content", "altered")).is_none());
        assert!(verify(good.trim_end()).is_none());
        assert!(verify(&(good.clone() + "extra\n")).is_none());
        assert!(verify(&good.replace("rows=1", "rows=2")).is_some()); // Count is checked against parsed rows by the importer.
    }
}

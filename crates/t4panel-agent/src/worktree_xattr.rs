//! Bounded preservation of user-controlled attributes during atomic saves.
use rustix::fs::{XattrFlags, fgetxattr, flistxattr, fsetxattr};
use std::{ffi::CString, fs::File, io};

const MAX_LIST: usize = 65_536;
const MAX_VALUE: usize = 65_536;
const MAX_TOTAL: usize = 1024 * 1024;
const MAX_COUNT: usize = 128;
const ACL: &[u8] = b"system.posix_acl_access";
const DEFAULT_ACL: &[u8] = b"system.posix_acl_default";

pub(crate) type Attributes = Vec<(CString, Vec<u8>)>;

fn names(raw: &[u8], directory: bool) -> io::Result<Vec<CString>> {
    if raw.is_empty() {
        return Ok(Vec::new());
    }
    if raw.last() != Some(&0) {
        return Err(io::ErrorKind::InvalidData.into());
    }
    let mut result = Vec::new();
    for name in raw[..raw.len() - 1].split(|byte| *byte == 0) {
        if name == ACL || (directory && name == DEFAULT_ACL) {
            continue;
        }
        if !name.starts_with(b"user.") || name.len() <= 5 || name.len() > 255 {
            return Err(io::ErrorKind::PermissionDenied.into());
        }
        result.push(CString::new(name).map_err(|_| io::ErrorKind::InvalidData)?);
        if result.len() > MAX_COUNT {
            return Err(io::ErrorKind::InvalidData.into());
        }
    }
    result.sort_unstable_by(|a, b| a.as_bytes().cmp(b.as_bytes()));
    if result.windows(2).any(|pair| pair[0] == pair[1]) {
        return Err(io::ErrorKind::InvalidData.into());
    }
    Ok(result)
}

pub(crate) fn read(file: &File) -> io::Result<Attributes> {
    read_attributes(file, false)
}

pub(crate) fn read_directory(file: &File) -> io::Result<Attributes> {
    read_attributes(file, true)
}

fn read_attributes(file: &File, directory: bool) -> io::Result<Attributes> {
    let mut list = vec![0u8; MAX_LIST];
    let length = flistxattr(file, &mut list[..])?;
    let mut result = Vec::new();
    let mut total = 0usize;
    for name in names(&list[..length], directory)? {
        let mut value = vec![0u8; MAX_VALUE];
        let size = fgetxattr(file, name.as_c_str(), &mut value[..])?;
        total = total
            .checked_add(size + name.as_bytes().len())
            .filter(|sum| *sum <= MAX_TOTAL)
            .ok_or(io::ErrorKind::InvalidData)?;
        value.truncate(size);
        result.push((name, value));
    }
    Ok(result)
}

pub(crate) fn write(file: &File, attributes: &Attributes) -> io::Result<()> {
    for (name, value) in attributes {
        fsetxattr(file, name.as_c_str(), value, XattrFlags::empty())?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_privileged_and_malformed_attribute_names() {
        assert_eq!(
            names(b"user.test\0system.posix_acl_access\0", false)
                .unwrap()
                .len(),
            1
        );
        assert!(names(b"system.posix_acl_default\0", false).is_err());
        assert!(
            names(b"system.posix_acl_default\0", true)
                .unwrap()
                .is_empty()
        );
        assert!(names(b"security.capability\0", false).is_err());
        assert!(names(b"trusted.key\0", false).is_err());
        assert!(names(b"user.\0", false).is_err());
        assert!(names(b"user.test", false).is_err());
        assert!(names(b"user.a\0user.a\0", false).is_err());
        assert!(names(&b"user.a\0".repeat(MAX_COUNT + 1), false).is_err());
    }
}

//! Preserve ordinary source metadata before publishing a copied inode.
use rustix::fs::{Mode, XattrFlags, fchmod, fgetxattr, fremovexattr, fsetxattr};
use std::{
    fs::File,
    io,
    os::unix::fs::{MetadataExt, fchown},
};

fn read_acl(file: &File, name: &str) -> io::Result<Option<Vec<u8>>> {
    let mut bytes = [0u8; 16384];
    match fgetxattr(file, name, &mut bytes[..]) {
        Ok(length) => Ok(Some(bytes[..length].to_vec())),
        Err(rustix::io::Errno::NODATA) => Ok(None),
        Err(error) => Err(error.into()),
    }
}

fn set_acl(file: &File, name: &str, value: Option<&[u8]>) -> io::Result<()> {
    match value {
        Some(acl) => fsetxattr(file, name, acl, XattrFlags::empty())?,
        None => match fremovexattr(file, name) {
            Ok(()) | Err(rustix::io::Errno::NODATA) => (),
            Err(error) => return Err(error.into()),
        },
    }
    Ok(())
}

fn verify(
    dest: &File,
    original: &std::fs::Metadata,
    read: fn(&File) -> io::Result<crate::worktree_xattr::Attributes>,
    attributes: &crate::worktree_xattr::Attributes,
    names: &[&str],
    acls: &[Option<Vec<u8>>],
) -> io::Result<()> {
    let current = dest.metadata()?;
    if current.uid() != original.uid()
        || current.gid() != original.gid()
        || current.mode() & 0o777 != original.mode() & 0o777
        || read(dest)? != *attributes
    {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            "copied metadata differs",
        ));
    }
    for (name, value) in names.iter().zip(acls) {
        if read_acl(dest, name)? != *value {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                "copied ACL differs",
            ));
        }
    }
    Ok(())
}

pub(crate) fn apply(src: &File, dest: &File, directory: bool) -> io::Result<()> {
    let original = src.metadata()?;
    if original.mode() & 0o7000 != 0 {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            "special mode bits",
        ));
    }
    let read: fn(&File) -> io::Result<crate::worktree_xattr::Attributes> = if directory {
        crate::worktree_xattr::read_directory
    } else {
        crate::worktree_xattr::read
    };
    let attributes = read(src)?;
    let names: &[&str] = if directory {
        &["system.posix_acl_access", "system.posix_acl_default"]
    } else {
        &["system.posix_acl_access"]
    };
    let acls = names
        .iter()
        .map(|name| read_acl(src, name))
        .collect::<io::Result<Vec<_>>>()?;
    crate::worktree_xattr::write(dest, &attributes)?;
    fchmod(dest, Mode::from_bits_truncate(original.mode() & 0o777))?;
    for (name, value) in names.iter().zip(&acls) {
        set_acl(dest, name, value.as_deref())?;
    }
    let current = dest.metadata()?;
    if current.uid() != original.uid() || current.gid() != original.gid() {
        fchown(dest, Some(original.uid()), Some(original.gid()))
            .map_err(|error| io::Error::new(error.kind(), format!("copy ownership: {error}")))?;
    }
    verify(dest, &original, read, &attributes, names, &acls)
}

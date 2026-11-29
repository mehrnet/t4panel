export function validSourcePath(path: string) {
  return path.length <= 240 && /\.(php|html|css|js|txt|md)$/.test(path)
    && path.split("/").every((part) => /^[A-Za-z0-9_-][A-Za-z0-9._-]*$/.test(part)
      && !/^(config|secrets|credentials)$/i.test(part))
    && !/config|secret|credential|token|password/i.test(path.split("/").at(-1) ?? "");
}

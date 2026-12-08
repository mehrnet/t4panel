<?php
// Tokenize, never execute, the approved pilot's PHP configuration from stdin.
$source = stream_get_contents(STDIN, 1048577);
if ($source === false || strlen($source) > 1048576) { exit(1); }
$tokens = token_get_all($source);
$parts = [];
$offset = 0;
$depth = 0;
foreach ($tokens as $token) {
    $text = is_array($token) ? $token[1] : $token;
    $parts[] = ['id' => is_array($token) ? $token[0] : null, 'text' => $text, 'start' => $offset, 'depth' => $depth];
    if (!is_array($token) && $text === '{') { $depth++; }
    if (!is_array($token) && $text === '}') { $depth--; }
    $offset += strlen($text);
}
$wanted = ['$dbhost', '$dbname', '$usernamedb', '$passworddb'];
$found = [];
$next = static function (int $i) use ($parts): int {
    while (isset($parts[$i]) && in_array($parts[$i]['id'], [T_WHITESPACE, T_COMMENT, T_DOC_COMMENT], true)) { $i++; }
    return $i;
};
$forbidden = [T_INCLUDE, T_INCLUDE_ONCE, T_REQUIRE, T_REQUIRE_ONCE, T_EVAL, T_GLOBAL, T_UNSET];
$mutations = ['+=', '-=', '*=', '/=', '%=', '.=', '&=', '|=', '^=', '<<=', '>>=', '??=', '**=', '++', '--', '[', '->', '?->'];
foreach ($parts as $i => $part) {
    if (in_array($part['id'], $forbidden, true) || ($part['id'] === null && $part['text'] === '$')
        || ($part['id'] === T_VARIABLE && $part['text'] === '$GLOBALS')
        || ($part['id'] === T_STRING && strtolower($part['text']) === 'extract')) { exit(1); }
    if ($part['id'] !== T_VARIABLE || !in_array($part['text'], $wanted, true)) { continue; }
    $previous = $i - 1;
    while ($previous >= 0 && in_array($parts[$previous]['id'], [T_WHITESPACE, T_COMMENT, T_DOC_COMMENT], true)) { $previous--; }
    if (in_array($parts[$next($i + 1)]['text'] ?? null, $mutations, true)
        || in_array($parts[$previous]['text'] ?? null, ['++', '--', '&'], true)) { exit(1); }
}
foreach ($parts as $i => $part) {
    if ($part['id'] !== T_VARIABLE || !in_array($part['text'], $wanted, true)) { continue; }
    $equal = $next($i + 1);
    if (($parts[$equal]['text'] ?? null) !== '=' || ($parts[$equal]['id'] ?? null) !== null) { continue; }
    $previous = $i - 1;
    while ($previous >= 0 && in_array($parts[$previous]['id'], [T_WHITESPACE, T_COMMENT, T_DOC_COMMENT], true)) { $previous--; }
    if ($part['depth'] !== 0 || $previous < 0 || !($parts[$previous]['id'] === T_OPEN_TAG
        || in_array($parts[$previous]['text'], [';', '}'], true))) { exit(1); }
    $value = $next($equal + 1);
    $end = $next($value + 1);
    $literal = $parts[$value]['text'] ?? '';
    $unquoted = substr($literal, 1, -1);
    if (isset($found[$part['text']]) || ($parts[$value]['id'] ?? null) !== T_CONSTANT_ENCAPSED_STRING
        || ($parts[$end]['text'] ?? null) !== ';' || strlen($literal) < 3
        || !in_array($literal[0], ["'", '"'], true) || !preg_match('/\A[A-Za-z0-9_.:-]+\z/D', $unquoted)
        || $literal[0] !== $literal[strlen($literal) - 1]) { exit(1); }
    $found[$part['text']] = ['start' => $parts[$value]['start'], 'end' => $parts[$value]['start'] + strlen($literal)];
    if (in_array($part['text'], ['$dbhost', '$dbname'], true)) { $found[$part['text']]['value'] = $unquoted; }
}
if (count($found) !== count($wanted)) { exit(1); }
echo json_encode($found, JSON_THROW_ON_ERROR);

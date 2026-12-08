#!/usr/bin/env python3
"""Synthetic PHP config variants that must not be used for a pilot switch."""


def variants(original):
    return (original + "\n$dbhost = 'localhost';\n",
            original.replace("$dbhost = 'localhost';", "if (true) { $dbhost = 'localhost'; }"),
            original.replace("$dbhost = 'localhost';", "if (true) $dbhost = 'localhost';"),
            original.replace("$dbname = 'fence_test';", "$dbname = getenv('DB');"),
            original + "\n$usernamedb .= 'suffix';\n", original + "\n++$passworddb;\n",
            original + "\nunset($dbname);\n", original + "\n$GLOBALS['dbhost'] = 'other';\n",
            original + "\n$variable = 'usernamedb'; $$variable = 'other';\n",
            original + "\nextract([]);\n", original + "\ninclude 'another-config.php';\n")

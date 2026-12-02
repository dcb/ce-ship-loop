# awk library of `mine`: normalizes shell commands and message texts so that no
# quoted string, path, id, number or credential value survives. POSIX awk only
# (no lookbehind, no interval expressions): a regex engine is compiled once
# here, where jq would compile it on every call.
# Newlines inside a command arrive as \001.

function trim(s) { gsub(/^[ \t]+|[ \t]+$/, "", s); return s }

# cut heredoc bodies; the rest of the header line stays
function cut_heredoc(s,    pos, rest, tag, n, L, i, found, out, m, len, pre) {
  out = ""
  while (index(s, "<<") > 0) {
    if (!match(s, /<<-?[ \t]*['"]?[A-Za-z_][A-Za-z0-9_]*['"]?/)) break
    if (RSTART > 1 && substr(s, RSTART - 1, 1) == "<") {   # <<< is a here-string
      out = out substr(s, 1, RSTART + 2); s = substr(s, RSTART + 3); continue
    }
    pre = substr(s, 1, RSTART - 1); m = substr(s, RSTART, RLENGTH); rest = substr(s, RSTART + RLENGTH)
    tag = m; sub(/^<<-?[ \t]*['"]?/, "", tag); sub(/['"]$/, "", tag)
    n = split(rest, L, "\001"); found = 0
    for (i = 2; i <= n; i++) if (length(L[i]) <= length(tag) + 8 && trim(L[i]) == tag) { found = i; break }
    out = out pre "<<:" L[1]
    s = ""
    if (found) for (i = found + 1; i <= n; i++) s = s "\001" L[i]
  }
  return out s
}

# every quoted string becomes S; an unterminated quote cuts the rest
function unquote(s,    out, i, c, j, k, len, chunk) {
  out = ""; len = length(s); i = 1
  while (i <= len) {
    chunk = substr(s, i)
    if (!match(chunk, /['"]/)) { out = out chunk; break }
    out = out substr(chunk, 1, RSTART - 1); i += RSTART - 1
    c = substr(s, i, 1)
    if (c == "'") {
      j = index(substr(s, i + 1), "'")
      if (j == 0) { out = out "S"; break }
      out = out "S"; i += j + 1
    } else {
      k = i + 1
      while (k <= len) { c = substr(s, k, 1); if (c == "\\") k += 2; else if (c == "\"") break; else k++ }
      if (k > len) { out = out "S"; break }
      out = out "S"; i = k + 1
    }
  }
  return out
}

function clean(s) { if (index(s, "<<") > 0) s = cut_heredoc(s); return unquote(s) }

# digit runs that do not follow a letter become N
function numbers(t,    out, i, c, inword, len, j) {
  out = ""; len = length(t); inword = 0; i = 1
  while (i <= len) {
    c = substr(t, i, 1)
    if (c ~ /[A-Za-z_]/) { inword = 1; out = out c; i++ }
    else if (c ~ /[0-9]/) {
      if (inword) { out = out c; i++ }
      else {
        j = i; while (j <= len && substr(t, j, 1) ~ /[0-9]/) j++
        while (j < len && substr(t, j, 1) == "." && substr(t, j + 1, 1) ~ /[0-9]/) { j++; while (j <= len && substr(t, j, 1) ~ /[0-9]/) j++ }
        out = out "N"; i = j
      }
    } else { inword = 0; out = out c; i++ }
  }
  return out
}

function normtok(t) {
  if (substr(t, 1, 1) == "-" && index(t, "=")) { sub(/=.*$/, "=V", t); return t }
  if (index(t, "/")) return "P"
  if (index(t, "@")) return "E"
  if (index(t, "=")) { sub(/=.*$/, "=V", t); return t }
  if (length(t) >= 24) return "H"
  if (t ~ /[0-9]/) {
    if (length(t) == 36 && t ~ /^[0-9a-fA-F]+-[0-9a-fA-F]+-[0-9a-fA-F]+-[0-9a-fA-F]+-[0-9a-fA-F]+$/) return "H"
    if (length(t) >= 7 && t ~ /^[0-9a-f]+$/) return "H"
    if (length(t) >= 16 && t ~ /[A-Za-z]/) return "H"
    return numbers(t)
  }
  return t
}

function credential(t) { t = tolower(t); return (index(t, "pass") || index(t, "secret") || index(t, "token") || index(t, "key") || index(t, "auth") || index(t, "cred")) }

# the words of one shell segment: command word (basename) and normalized arguments
# W[] gets the words, the return value is their count; `limit` words at most
function words(seg, W, limit,    T, n, i, k, m, skip, t, prev, v) {
  n = split(seg, T, /[ \t]+/); m = 0; skip = 0; prev = ""
  for (i = 1; i <= n && i <= 12; i++) {
    t = T[i]
    if (t == "") continue
    if (m == 0 && t ~ /^[A-Za-z_][A-Za-z0-9_]*=/) continue       # leading VAR=value
    if (skip) { skip = 0; continue }
    if (t == ">" || t == ">>" || t == "<" || t == "1>" || t == "2>" || t == "2>>" || t == "&>" || t == "&>>") { skip = 1; continue }
    if (substr(t, 1, 1) == ">" || substr(t, 1, 1) == "<" || t ~ /^[0-9]+>/) continue
    m++
    if (m == 1) { sub(/^.*\//, "", t); v = t }
    else if (substr(prev, 1, 1) == "-" && !index(prev, "=") && credential(prev) && substr(t, 1, 1) != "-") v = "R"
    else v = normtok(t)
    W[m] = v; prev = T[i]
    if (limit > 0 && m >= limit) break
  }
  return m
}

function segments(s, SEG,    n) {
  gsub(/[(){}`]/, " ", s); gsub(/\001/, ";", s); gsub(/&&|\|\|/, ";", s); gsub(/\|/, ";", s)
  return split(s, SEG, ";")
}

function cmd_pattern(c,    SEG, n, i, W, m, k, line, out, cdline) {
  n = segments(c, SEG); out = ""; cdline = ""
  for (i = 1; i <= n; i++) {
    delete W; m = words(SEG[i], W, 3)
    if (m == 0) continue
    if (W[1] == "cd") { if (cdline == "") cdline = "cd" (m > 1 ? " P" : ""); continue }   # a cd prefix only fragments the patterns
    line = W[1]; for (k = 2; k <= m && k <= 3; k++) line = line " " W[k]
    out = out (out == "" ? "" : " | ") line
  }
  return (out == "") ? cdline : out
}

# a short readable head of the command, quotes gone, credential values gone
function head_clean(c,    s, T, n, i, out, prev, t, k) {
  s = c; gsub(/\001/, " ", s); gsub(/[ \t]+/, " ", s)
  n = split(s, T, " "); out = ""; prev = ""
  for (i = 1; i <= n; i++) {
    t = T[i]
    if (prev != "" && substr(prev, 1, 1) == "-" && !index(prev, "=") && credential(prev) && substr(t, 1, 1) != "-") t = "R"
    else if (index(t, "://")) t = "URL"
    else if (index(t, "@")) t = "E"
    else if (index(t, "=")) { k = t; sub(/=.*$/, "", k); t = (length(k) > 40 ? "H" : k) "=V" }
    else if (index(t, "?")) { sub(/\?.*$/, "?V", t) }
    else if (length(t) >= 24 || (length(t) >= 7 && t ~ /^[0-9a-f]+$/ && t ~ /[0-9]/) || t ~ /^[0-9][0-9][0-9][0-9][0-9][0-9]+$/) t = "H"
    prev = T[i]
    out = out (out == "" ? "" : " ") t
    if (length(out) >= 100) break
  }
  return substr(out, 1, 100)
}

# the file a cat/tail polls (first command of the line), else ""
function polled_file(c,    SEG, n, T, m, i, t, f, first) {
  n = segments(c, SEG)
  if (n < 1) return ""
  m = split(SEG[1], T, /[ \t]+/); first = ""; f = ""
  for (i = 1; i <= m; i++) {
    t = T[i]; if (t == "") continue
    if (first == "") { if (t ~ /^[A-Za-z_][A-Za-z0-9_]*=/) continue; sub(/^.*\//, "", t); first = t; continue }
    if (t == ">" || t == ">>" || t == "<" || t == "2>") break
    if (substr(t, 1, 1) == "-" || t ~ /^[0-9]+$/) continue
    f = T[i]
  }
  return (first == "cat" || first == "tail") ? f : ""
}

# a message text, first 100 characters, normalized like commands
function text_norm(s,    T, n, i, out) {
  s = clean(s); gsub(/[\001 \t]+/, " ", s)
  n = split(s, T, " "); out = ""
  for (i = 1; i <= n; i++) if (T[i] != "") out = out (out == "" ? "" : " ") normtok(T[i])
  return substr(out, 1, 100)
}

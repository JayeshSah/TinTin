# Bash runs this before the command. One pass, one start: only one of two commands can make the claim file (two `rm` can both succeed on Windows).
for jarvis_pass in "${JARVIS_PASS:-none}"-*; do
  if [ -f "$jarvis_pass" ] && ( set -C; : > "${jarvis_pass%-*}.used.${jarvis_pass##*-}" ) 2>/dev/null; then
    rm -- "$jarvis_pass"; unset BASH_ENV JARVIS_PASS; break
  fi
done
if [ -n "${BASH_ENV+x}" ]; then
  echo "Not allowed: the safety lock has not seen this line. Begin with the program itself, write files with the edit tool, and use the workdir of the tool for another folder." >&2
  exit 126
fi
unset jarvis_pass

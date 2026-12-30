// A command only runs with a pass: guard.py writes one for exactly this line after the lock has agreed.
// OpenCode itself asks nothing for some lines (`cd . > file`, `export A; cd . > file`, `2> file`). They never get a pass.
// This hook runs before the question, so it only puts gate.sh in front: bash runs that file first, after the question.
import { createHash } from "node:crypto"
import { existsSync } from "node:fs"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

const HERE = dirname(fileURLToPath(import.meta.url))
const plain = (path) => path.replaceAll("\\", "/")

const SKIPS = /^(POSIXLY_CORRECT|SHELLOPTS|BASHOPTS|PS4|SSH2?_CLIENT|BASH_FUNC_.*)$/i // with these, bash skips BASH_ENV or runs something before it

export function gate(event, folder) {
  const shell = event.shell ?? ""
  if (!/(^|[\\/])bash(\.exe)?$/i.test(shell) || /[\\/]windows(apps)?[\\/]/i.test(shell)) throw new Error(`Not allowed: commands need Git Bash, not ${shell}`) // the one of Windows is Linux and does not get BASH_ENV
  const off = Object.keys(event.env).find((k) => SKIPS.test(k))
  if (off || !existsSync(join(HERE, "gate.sh"))) throw new Error(`Not allowed: the gate of the safety lock would not run (${off ?? "gate.sh is missing"})`)
  const name = createHash("sha256").update(String(event.command), "utf8").digest("hex")
  Object.assign(event.env, { BASH_ENV: plain(join(HERE, "gate.sh")), JARVIS_PASS: plain(join(folder, name)) })
}

export default {
  id: "jarvis-first-check",
  async setup(ctx) {
    const folder = process.env.JARVIS_PASSES
    if (!folder) throw new Error("JARVIS_PASSES is missing")
    await ctx.shell.hook("create.before", (event) => gate(event, folder))
    // This isolated TinTin server always queues owner text behind the active
    // provider execution. Do not execute local actions here: prompt hooks
    // transform input, they cannot return a validated local action result.
    await ctx.session.hook("prompt", (event) => { event.delivery = "queue" })

  },
}

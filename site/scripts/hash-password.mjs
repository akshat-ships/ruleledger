// Prints a CONSOLE_OPERATORS entry for one operator. The password is read from a hidden prompt (never echoed, never in
// shell history) and only its scrypt hash is printed. Usage: npm run hash-password -- you@company.com
import { randomBytes, scryptSync } from "node:crypto";
import { stdin, stdout } from "node:process";

const email = (process.argv[2] ?? "").trim().toLowerCase();
if (!email.includes("@")) {
  console.error("Usage: npm run hash-password -- you@company.com");
  process.exit(1);
}

function hidden(prompt) {
  return new Promise((resolve) => {
    stdout.write(prompt);
    let value = "";
    stdin.setRawMode(true);
    stdin.resume();
    stdin.setEncoding("utf8");
    const onData = (ch) => {
      if (ch === "\r" || ch === "\n") { stdin.setRawMode(false); stdin.pause(); stdin.off("data", onData); stdout.write("\n"); resolve(value); }
      else if (ch === "\u0003") { stdout.write("\n"); process.exit(130); }
      else if (ch === "\u007f") value = value.slice(0, -1);
      else value += ch;
    };
    stdin.on("data", onData);
  });
}

const first = await hidden("Password (12+ characters, not shown): ");
const again = await hidden("Same password again: ");
if (first !== again) { console.error("The two passwords differ. Nothing printed."); process.exit(1); }
if (first.length < 12) { console.error("Use at least 12 characters. Nothing printed."); process.exit(1); }
const salt = randomBytes(16);
const hash = scryptSync(first, salt, 32, { N: 16384, r: 8, p: 1 }).toString("base64url");
console.log(`\nAdd this to CONSOLE_OPERATORS in Vercel (comma-separate several operators):\n${email}=scrypt$16384$${salt.toString("base64url")}$${hash}`);

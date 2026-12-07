/** Pages need a signed-in user, except in local development with a fixed token (Next 16 "proxy", formerly middleware). */
import { withAuth } from "next-auth/middleware";
import { NextResponse } from "next/server";

const auth = withAuth({ pages: { signIn: "/signin" } });

export default function proxy(...args: Parameters<typeof auth>) {
  if (process.env.RULELEDGER_DEV_TOKEN && process.env.NODE_ENV !== "production") return NextResponse.next();
  // Client approvers have no account: their single-change link is checked by the API, not by a sign-in.
  if (args[0].nextUrl.pathname === "/approve" || args[0].nextUrl.pathname === "/signin") return NextResponse.next();
  return auth(...args);
}

// API routes check the token themselves and answer 401 (not a sign-in page).
export const config = { matcher: ["/((?!api/|_next/static|_next/image|favicon.ico|icon.svg).*)"] };

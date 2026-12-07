/**
 * Sign-in with Microsoft Entra ID. The access token for the Ruleledger API stays in the
 * encrypted session cookie and is only read on the server by the API proxy; the browser's
 * session object carries the user's name and nothing else.
 */
import type { NextAuthOptions } from "next-auth";
import AzureADProvider from "next-auth/providers/azure-ad";
import type { JWT } from "next-auth/jwt";

const tenant = process.env.AZURE_AD_TENANT_ID ?? "";

async function refresh(token: JWT): Promise<JWT> {
  try {
    const response = await fetch(`https://login.microsoftonline.com/${tenant}/oauth2/v2.0/token`, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        client_id: process.env.AZURE_AD_CLIENT_ID ?? "",
        client_secret: process.env.AZURE_AD_CLIENT_SECRET ?? "",
        grant_type: "refresh_token",
        refresh_token: String(token.refreshToken ?? ""),
        scope: `openid profile offline_access ${process.env.RULELEDGER_API_SCOPE ?? ""}`,
      }),
      cache: "no-store",
    });
    const data = await response.json();
    if (!response.ok || typeof data.access_token !== "string") throw new Error("refresh failed");
    return {
      ...token,
      accessToken: data.access_token,
      expiresAt: Math.floor(Date.now() / 1000) + Number(data.expires_in ?? 300),
      refreshToken: data.refresh_token ?? token.refreshToken,
      error: undefined,
    };
  } catch {
    return { ...token, accessToken: undefined, error: "RefreshFailed" };
  }
}

export const authOptions: NextAuthOptions = {
  providers: [
    AzureADProvider({
      clientId: process.env.AZURE_AD_CLIENT_ID ?? "",
      clientSecret: process.env.AZURE_AD_CLIENT_SECRET ?? "",
      tenantId: tenant,
      authorization: { params: { scope: `openid profile offline_access ${process.env.RULELEDGER_API_SCOPE ?? ""}` } },
      checks: ["pkce", "state"],
    }),
  ],
  pages: { signIn: "/signin", error: "/signin" },
  session: { strategy: "jwt", maxAge: 8 * 60 * 60 },
  callbacks: {
    async jwt({ token, account }) {
      if (account) {
        return { ...token, accessToken: account.access_token, refreshToken: account.refresh_token, expiresAt: account.expires_at };
      }
      if (typeof token.expiresAt === "number" && Date.now() / 1000 < token.expiresAt - 60) return token;
      return refresh(token);
    },
    async session({ session, token }) {
      // Never copy tokens into the session the browser can read.
      return { ...session, error: token.error } as typeof session;
    },
  },
};

/** Development without an identity provider: a fixed token, refused in production. */
export function devToken(): string | null {
  const token = process.env.RULELEDGER_DEV_TOKEN;
  if (!token) return null;
  if (process.env.NODE_ENV === "production") throw new Error("RULELEDGER_DEV_TOKEN must not be set in production");
  return token;
}

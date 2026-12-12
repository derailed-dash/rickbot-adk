import NextAuth, { NextAuthOptions } from "next-auth"
import GoogleProvider from "next-auth/providers/google"
import GitHubProvider from "next-auth/providers/github"
import CredentialsProvider from "next-auth/providers/credentials"

const providers: any[] = [
    GoogleProvider({
      clientId: process.env.GOOGLE_CLIENT_ID || "",
      clientSecret: process.env.GOOGLE_CLIENT_SECRET || "",
    }),
    GitHubProvider({
      clientId: process.env.GITHUB_CLIENT_ID || "",
      clientSecret: process.env.GITHUB_CLIENT_SECRET || "",
    }),
];

// Conditionally add Mock Provider (server-only env var; never use NEXT_PUBLIC_* here)
const allowMockAuth =
  process.env.NODE_ENV === "development" ||
  (process.env.NODE_ENV !== "production" && process.env.ALLOW_MOCK_AUTH === "true");

if (allowMockAuth) {
  providers.push(
    CredentialsProvider({
      id: "mock",
      name: "Mock Login",
      credentials: {
        username: { label: "Username", type: "text", placeholder: "mockuser" },
      },
      async authorize(credentials) {
           const sanitize = (v: string) => v.replaceAll(":", "_");
           const mockEmail = sanitize(process.env.MOCK_AUTH_USER || "mock@example.com");
           const rawName = sanitize(credentials?.username || "Mock User");
           const mockId = sanitize(credentials?.username || "mock-123");
           return {
             id: mockId.startsWith("mock-") ? mockId : `mock-${mockId}`,
             name: rawName,
             email: mockEmail,
             image: "/avatars/dazbo.png"
           }
      }
    })
  )
}

export const authOptions: NextAuthOptions = {
  providers,
  callbacks: {
    async jwt({ token, account, user }) {
      // Persist the OAuth access_token to the token right after signin
      if (account) {
        token.accessToken = account.access_token
        token.provider = account.provider
        
        // Handle Mock Provider specifically
        if (account.provider === 'mock' && user) {
             const cleanId = user.id.replace('mock-', '');
             token.idToken = `mock:${cleanId}:${user.email}:${user.name}`;
        } else {
             token.idToken = account.id_token
        }
      }
      
      return token
    },
    async session({ session, token, user }) {
      // Send properties to the client, like an access_token from a provider.
      session.accessToken = token.accessToken as string
      session.idToken = token.idToken as string
      session.provider = token.provider as string
      if (session.user) {
         session.user.id = token.sub as string
      }
      return session
    }
  },
  secret: process.env.NEXTAUTH_SECRET,
}

export default NextAuth(authOptions)

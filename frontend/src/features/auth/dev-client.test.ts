import { jsonResponse, problem, routeApi } from "@/test/fetch-mock";

import { createDevAuthClient } from "./dev-client";
import { AuthError } from "./types";

function memoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    get length() {
      return data.size;
    },
    clear: () => data.clear(),
    getItem: (k) => data.get(k) ?? null,
    key: (i) => [...data.keys()][i] ?? null,
    removeItem: (k) => void data.delete(k),
    setItem: (k, v) => void data.set(k, v),
  };
}

describe("dev auth client", () => {
  it("signs in through the API's dev token endpoint and notifies listeners", async () => {
    const seen = routeApi({
      "POST /api/v1/auth/dev/token": () => jsonResponse({ access_token: "tok", token_type: "bearer", expires_in: 3600 }),
    });
    const client = createDevAuthClient(memoryStorage());
    const listener = vi.fn();
    client.subscribe(listener);
    await client.signIn({ email: " Alice@Example.com ", password: "" });
    expect(seen[0]!.body).toMatchObject({ email: "alice@example.com", email_verified: true });
    expect((await client.getSession())?.accessToken).toBe("tok");
    expect(listener).toHaveBeenCalledWith(expect.objectContaining({ email: "alice@example.com" }));
    await client.signOut();
    expect(await client.getSession()).toBeNull();
    expect(listener).toHaveBeenLastCalledWith(null);
  });

  it("explains when the API has dev sign-in disabled", async () => {
    routeApi({ "POST /api/v1/auth/dev/token": () => problem(404, "not-found", "Not found.") });
    const client = createDevAuthClient(memoryStorage());
    await expect(client.signIn({ email: "a@example.com", password: "" })).rejects.toThrow(/not enabled/);
  });

  it("drops expired or corrupt sessions", async () => {
    const storage = memoryStorage();
    storage.setItem("nexus.dev-session", JSON.stringify({ accessToken: "t", email: "a@b.c", expiresAt: Date.now() - 1 }));
    const client = createDevAuthClient(storage);
    expect(await client.getSession()).toBeNull();
    storage.setItem("nexus.dev-session", "{nope");
    expect(await client.getSession()).toBeNull();
    expect(storage.getItem("nexus.dev-session")).toBeNull();
  });

  it("does not pretend to support passwords or email flows", async () => {
    const client = createDevAuthClient(memoryStorage());
    expect(client.features).toEqual({ passwords: false, emailVerification: false, passwordReset: false });
    await expect(client.requestPasswordReset("a@b.c")).rejects.toBeInstanceOf(AuthError);
    await expect(client.resendVerification("a@b.c")).rejects.toBeInstanceOf(AuthError);
    await expect(client.updatePassword("x")).rejects.toBeInstanceOf(AuthError);
  });
});

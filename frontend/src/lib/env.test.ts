describe("env", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  it("strips trailing slashes from the API base URL", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "https://api.example.com//");
    const { env } = await import("./env");
    expect(env.NEXT_PUBLIC_API_BASE_URL).toBe("https://api.example.com");
  });

  it("rejects non-http URLs", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "javascript:alert(1)");
    await expect(import("./env")).rejects.toThrow();
  });
});

describe("env auth configuration", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  it("defaults to dev auth", async () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_MODE", "");
    const { env } = await import("./env");
    expect(env.NEXT_PUBLIC_AUTH_MODE).toBe("dev");
  });

  it("requires the Supabase URL and key in supabase mode", async () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_MODE", "supabase");
    await expect(import("./env")).rejects.toThrow(/NEXT_PUBLIC_SUPABASE_URL/);
  });

  it("accepts a complete Supabase configuration and rejects unknown modes", async () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_MODE", "supabase");
    vi.stubEnv("NEXT_PUBLIC_SUPABASE_URL", "https://proj.supabase.co/");
    vi.stubEnv("NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY", "sb_publishable_0123456789abcdef");
    const { env } = await import("./env");
    expect(env.NEXT_PUBLIC_SUPABASE_URL).toBe("https://proj.supabase.co");
    vi.resetModules();
    vi.stubEnv("NEXT_PUBLIC_AUTH_MODE", "magic");
    await expect(import("./env")).rejects.toThrow();
  });
});

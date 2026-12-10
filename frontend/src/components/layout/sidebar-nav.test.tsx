import { screen } from "@testing-library/react";

import { renderWithProviders } from "@/test/render";

import { navigation } from "./navigation";
import { SidebarNav } from "./sidebar-nav";

vi.mock("next/navigation", () => ({ usePathname: () => "/" }));
// Every shipped feature is available now, so exercise the "not built yet" state with a stand-in.
vi.mock("./navigation", async (original) => {
  const actual = await original<typeof import("./navigation")>();
  const icon = actual.navigation[0]!.items[0]!.icon;
  return {
    ...actual,
    navigation: [
      ...actual.navigation,
      { label: "Later", items: [{ label: "Future feature", href: "/future", icon, availableInPhase: 9 }] },
    ],
  };
});

const unavailable = navigation.flatMap((s) => s.items).filter((i) => i.availableInPhase !== null);

describe("SidebarNav", () => {
  it("renders unavailable features as disabled, never as working links", () => {
    renderWithProviders(<SidebarNav />);
    expect(unavailable.length).toBeGreaterThan(0);
    for (const item of unavailable) {
      const element = screen.getByTestId(`nav-unavailable-${item.label}`);
      expect(element.tagName).not.toBe("A");
      expect(element).not.toHaveAttribute("href");
      expect(element).toHaveAttribute("aria-disabled", "true");
      expect(element).toHaveTextContent(`Phase ${item.availableInPhase}`);
    }
    // The only real links are features that exist today.
    const links = screen.getAllByRole("link").filter((el) => el.tagName === "A");
    // (a non-admin sees no admin-only items)
    expect(links.map((el) => el.textContent)).toEqual([
      "Ask",
      "Search",
      "Bookmarks",
      "Documents",
      "Collections",
      "Members",
      "Departments",
      "Organization",
      "System status",
    ]);
  });

  it("marks the current page", () => {
    renderWithProviders(<SidebarNav />);
    expect(screen.getByRole("link", { name: "System status" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("explains unavailable items to keyboard users", async () => {
    renderWithProviders(<SidebarNav />);
    screen.getByTestId("nav-unavailable-Future feature").focus();
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Planned for roadmap phase 9");
  });
});

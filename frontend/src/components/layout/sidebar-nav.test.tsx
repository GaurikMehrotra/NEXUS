import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { renderWithProviders } from "@/test/render";

import { navigation } from "./navigation";
import { SidebarNav } from "./sidebar-nav";

vi.mock("next/navigation", () => ({ usePathname: () => "/" }));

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
      "Search",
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
    await userEvent.tab();
    expect(screen.getByTestId("nav-unavailable-Ask")).toHaveFocus();
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Planned for roadmap phase 6");
  });
});

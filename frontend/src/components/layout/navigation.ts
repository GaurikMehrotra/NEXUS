import {
  Activity,
  Building2,
  Bookmark,
  FileText,
  FlaskConical,
  FolderTree,
  LayoutDashboard,
  Lightbulb,
  MailPlus,
  MessageSquareText,
  Network,
  ScrollText,
  Search,
  ShieldCheck,
  UsersRound,
  Users,
  type LucideIcon,
} from "lucide-react";

/**
 * The product's navigation. Items whose feature is not built yet are shown as
 * unavailable (with the roadmap phase), never as working links.
 */
export interface NavItem {
  label: string;
  href: string;
  icon: LucideIcon;
  /** Roadmap phase that delivers the feature; `null` when available now. */
  availableInPhase: number | null;
  /** Only owners and admins see it (the API enforces this independently). */
  adminOnly?: boolean;
}

export interface NavSection {
  label: string;
  items: NavItem[];
}

export const navigation: NavSection[] = [
  {
    label: "Knowledge",
    items: [
      { label: "Ask", href: "/ask", icon: MessageSquareText, availableInPhase: null },
      { label: "Search", href: "/search", icon: Search, availableInPhase: null },
      { label: "Bookmarks", href: "/bookmarks", icon: Bookmark, availableInPhase: null },
      { label: "Documents", href: "/documents", icon: FileText, availableInPhase: null },
      { label: "Collections", href: "/collections", icon: FolderTree, availableInPhase: null },
    ],
  },
  {
    label: "Administration",
    items: [
      { label: "Dashboard", href: "/dashboard", icon: LayoutDashboard, availableInPhase: null, adminOnly: true },
      { label: "Insights", href: "/insights", icon: Lightbulb, availableInPhase: null, adminOnly: true },
      { label: "Members", href: "/members", icon: Users, availableInPhase: null },
      { label: "Invitations", href: "/invitations", icon: MailPlus, availableInPhase: null, adminOnly: true },
      { label: "Groups", href: "/groups", icon: UsersRound, availableInPhase: null, adminOnly: true },
      { label: "Departments", href: "/departments", icon: Network, availableInPhase: null },
      { label: "Organization", href: "/organization", icon: Building2, availableInPhase: null },
      { label: "Access", href: "/access", icon: ShieldCheck, availableInPhase: null, adminOnly: true },
      { label: "Audit log", href: "/audit", icon: ScrollText, availableInPhase: null, adminOnly: true },
      { label: "Evaluation", href: "/evaluation", icon: FlaskConical, availableInPhase: null, adminOnly: true },
    ],
  },
  {
    label: "Platform",
    items: [{ label: "System status", href: "/", icon: Activity, availableInPhase: null }],
  },
];

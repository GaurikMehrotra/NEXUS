import {
  Activity,
  FileText,
  FlaskConical,
  FolderTree,
  MessageSquareText,
  ScrollText,
  ShieldCheck,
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
}

export interface NavSection {
  label: string;
  items: NavItem[];
}

export const navigation: NavSection[] = [
  {
    label: "Knowledge",
    items: [
      { label: "Ask", href: "/ask", icon: MessageSquareText, availableInPhase: 6 },
      { label: "Documents", href: "/documents", icon: FileText, availableInPhase: 3 },
      { label: "Collections", href: "/collections", icon: FolderTree, availableInPhase: 3 },
    ],
  },
  {
    label: "Administration",
    items: [
      { label: "Members", href: "/members", icon: Users, availableInPhase: 2 },
      { label: "Access", href: "/access", icon: ShieldCheck, availableInPhase: 3 },
      { label: "Audit log", href: "/audit", icon: ScrollText, availableInPhase: 2 },
      { label: "Evaluation", href: "/evaluation", icon: FlaskConical, availableInPhase: 5 },
    ],
  },
  {
    label: "Platform",
    items: [{ label: "System status", href: "/", icon: Activity, availableInPhase: null }],
  },
];

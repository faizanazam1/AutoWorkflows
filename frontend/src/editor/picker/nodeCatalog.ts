/**
 * The picker's list: the server's Node types, one entry per type (its newest version), grouped by
 * category. A Node type the server adds appears here with no change, under "Other" until
 * nodeVisuals.ts knows it.
 */
import type { NodeTypeInfo } from "../../api/types";
import {
  CATEGORY_STYLES,
  type CategoryStyle,
  type NodeCategory,
  visualFor,
} from "../nodeVisuals";

export interface PickerEntry {
  info: NodeTypeInfo;
  name: string;
  description: string;
  icon: ReturnType<typeof visualFor>["icon"];
  category: NodeCategory;
}

export interface PickerGroup {
  category: NodeCategory;
  style: CategoryStyle;
  entries: PickerEntry[];
}

export function pickerGroups(
  nodeTypes: readonly NodeTypeInfo[],
): PickerGroup[] {
  const newest = new Map<string, NodeTypeInfo>();
  for (const info of nodeTypes) {
    const seen = newest.get(info.type);
    if (!seen || info.type_version > seen.type_version) {
      newest.set(info.type, info);
    }
  }
  const groups = new Map<NodeCategory, PickerEntry[]>();
  for (const info of newest.values()) {
    const visual = visualFor(info.type);
    const entries = groups.get(visual.category) ?? [];
    entries.push({
      info,
      name: visual.label,
      description: visual.description,
      icon: visual.icon,
      category: visual.category,
    });
    groups.set(visual.category, entries);
  }
  return [...groups.entries()]
    .map(([category, entries]) => ({
      category,
      style: CATEGORY_STYLES[category],
      entries: entries.sort((a, b) => a.name.localeCompare(b.name)),
    }))
    .sort((a, b) => a.style.order - b.style.order);
}

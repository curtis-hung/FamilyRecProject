// Reusable drag-and-drop reordering primitives, shared by every list in the app
// (Categories, Accounts, and future panels). Wraps dnd-kit so each panel only
// supplies its rows and an `onReorder(ids)` callback — the sensor config, drag
// handle, and keyboard accessibility live here in one place.
//
// Usage:
//   <SortableList ids={orderedIds} onReorder={handleReorder}>
//     {orderedItems.map((item) => (
//       <SortableRow key={item.id} id={item.id}>
//         {({ setNodeRef, style, handleProps }) => (
//           <tr ref={setNodeRef} style={style}>
//             <td><DragHandle {...handleProps} /></td>
//             ...
//           </tr>
//         )}
//       </SortableRow>
//     ))}
//   </SortableList>
//
// Keyboard: focus the handle, Space to grab, arrows to move, Space to drop,
// Escape to cancel (dnd-kit's KeyboardSensor).

import type { CSSProperties, ReactNode } from "react";
import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import {
  SortableContext,
  arrayMove,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";

export function SortableList({
  ids,
  onReorder,
  children,
}: {
  ids: number[];
  onReorder: (orderedIds: number[]) => void;
  children: ReactNode;
}) {
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  function handleDragEnd(event: DragEndEvent) {
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const oldIdx = ids.indexOf(Number(active.id));
    const newIdx = ids.indexOf(Number(over.id));
    if (oldIdx < 0 || newIdx < 0) return;
    onReorder(arrayMove(ids, oldIdx, newIdx));
  }

  return (
    <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
      <SortableContext items={ids} strategy={verticalListSortingStrategy}>
        {children}
      </SortableContext>
    </DndContext>
  );
}

export interface DragProps {
  setNodeRef: (node: HTMLElement | null) => void;
  style: CSSProperties;
  handleProps: Record<string, unknown>;
  isDragging: boolean;
}

export function SortableRow({
  id,
  children,
}: {
  id: number;
  children: (drag: DragProps) => ReactNode;
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id,
  });
  const style: CSSProperties = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.4 : 1,
  };
  return <>{children({ setNodeRef, style, handleProps: { ...attributes, ...listeners }, isDragging })}</>;
}

export function DragHandle(props: Record<string, unknown>) {
  return (
    <button
      type="button"
      className="drag-handle"
      aria-label="Drag to reorder"
      title="Drag to reorder"
      {...props}
    >
      ⋮⋮
    </button>
  );
}

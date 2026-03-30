import * as React from "react";
import { cn } from "@/lib/utils";

interface SidebarProps extends React.HTMLAttributes<HTMLDivElement> {
  width?: string;
}

export function Sidebar({
  className,
  width = "w-64",
  children,
  ...props
}: SidebarProps) {
  return (
    <aside
      className={cn(
        "flex flex-col h-full bg-gray-50 border-r border-gray-200",
        width,
        className
      )}
      {...props}
    >
      {children}
    </aside>
  );
}

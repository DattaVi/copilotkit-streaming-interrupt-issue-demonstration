"use client";

import { CopilotChat } from "@copilotkit/react-ui";

interface ChatMessagesProps {
  className?: string;
}

export function ChatMessages({ className }: ChatMessagesProps) {
  return (
    <CopilotChat
      className={className}
      labels={{
        title: "Chat Agent",
        initial:
          "Hello! I can echo messages, tell you the current time, or add numbers. How can I help?",
        placeholder: "Type a message...",
      }}
    />
  );
}

(() => {
  "use strict";

  const roots = document.querySelectorAll("[data-rh-chatbot]");
  if (!roots.length) return;

  const faqs = [
    "How do I create a blood request?",
    "How can I track my blood request?",
    "Where can I see my previous requests?",
    "How does REDPULSE connect patients with donors?",
    "What are the different blood groups?",
    "Who can donate blood?"
  ];

  function getToken() {
    return localStorage.getItem("access_token") ||
           localStorage.getItem("token");
  }

  roots.forEach(root => {
    const messages = root.querySelector(".rh-messages");
    const input = root.querySelector(".rh-input");
    const send = root.querySelector(".rh-send");
    const toggle = root.querySelector(".rh-toggle");
    const close = root.querySelector(".rh-close");
    const faqContainer = root.querySelector(".rh-faqs");

    if (!messages || !input || !send || !faqContainer) return;

    function addMessage(text, kind) {
      const item = document.createElement("div");
      item.className = "rh-message " +
        (kind === "user" ? "rh-user" : "rh-bot");
      item.textContent = text;
      messages.appendChild(item);
      messages.scrollTop = messages.scrollHeight;
      return item;
    }

    async function sendMessage(raw) {
      const message = raw.trim();
      if (!message || send.disabled) return;

      addMessage(message, "user");
      input.value = "";
      send.disabled = true;
      send.textContent = "...";

      const pending = addMessage("", "bot");
      let receivedText = false;

      try {
        const headers = {
          "Content-Type": "application/json"
        };

        const token = getToken();
        if (token) {
          headers.Authorization = "Bearer " + token;
        }

        const response = await fetch("/api/chatbot/stream", {
          method: "POST",
          headers,
          body: JSON.stringify({ message })
        });

        if (!response.ok) {
          let errorData = {};
          try {
            errorData = await response.json();
          } catch (_) {}

          throw new Error(
            errorData.error ||
            errorData.message ||
            "The assistant is temporarily unavailable."
          );
        }

        if (!response.body) {
          throw new Error("Streaming is not supported by this browser.");
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        while (true) {
          const result = await reader.read();
          if (result.done) break;

          buffer += decoder.decode(result.value, { stream: true });

          const events = buffer.split("\n\n");
          buffer = events.pop() || "";

          for (const event of events) {
            const line = event
              .split("\n")
              .find(value => value.startsWith("data:"));

            if (!line) continue;

            let data;
            try {
              data = JSON.parse(line.slice(5).trim());
            } catch (_) {
              continue;
            }

            if (data.error) {
              throw new Error(data.error);
            }

            if (data.token) {
              pending.textContent += data.token;
              receivedText = true;
              messages.scrollTop = messages.scrollHeight;
            }
          }
        }

        buffer += decoder.decode();

        if (buffer.trim()) {
          const line = buffer.split("\n")
            .find(value => value.startsWith("data:"));

          if (line) {
            const data = JSON.parse(line.slice(5).trim());

            if (data.error) throw new Error(data.error);

            if (data.token) {
              pending.textContent += data.token;
              receivedText = true;
            }
          }
        }

        if (!receivedText) {
          pending.textContent =
            "I couldn't generate a response. Please try again.";
        }

      } catch (error) {
        pending.textContent = error.message ||
          "Unable to connect. Please try again.";
      } finally {
        send.disabled = false;
        send.textContent = "Send";
        messages.scrollTop = messages.scrollHeight;
        input.focus();
      }
    }

    if (toggle) {
      toggle.addEventListener("click", () => {
        const opened = root.classList.toggle("rh-open");
        toggle.setAttribute("aria-expanded", String(opened));
        if (opened) input.focus();
      });
    }

    if (close) {
      close.addEventListener("click", () => {
        root.classList.remove("rh-open");
        if (toggle) toggle.setAttribute("aria-expanded", "false");
      });
    }

    send.addEventListener("click", () => sendMessage(input.value));

    input.addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        sendMessage(input.value);
      }
    });

    faqs.forEach(question => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "rh-faq";
      button.textContent = question;
      button.addEventListener("click", () => sendMessage(question));
      faqContainer.appendChild(button);
    });

    addMessage(
      "Hello! I'm the REDPULSE assistant. Ask me about using the platform, blood requests, donors, or general blood donation information.",
      "bot"
    );
  });
})();

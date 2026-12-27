// Voice ordering with the browser's own speech tools (best in Chrome). No extra service needed.
import { useRef, useState } from "react";

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;

export function useVoice(onHeard) {
  const [listening, setListening] = useState(false);
  const recognition = useRef(null);
  const speakNext = useRef(false); // answer aloud only when the user spoke

  function toggle() {
    if (listening) return recognition.current.stop();
    window.speechSynthesis?.cancel();
    const r = new Recognition();
    r.lang = "en-IN"; // understands Indian English and most Hinglish
    r.onresult = (event) => {
      speakNext.current = true;
      onHeard(event.results[0][0].transcript);
    };
    r.onend = () => setListening(false);
    r.start();
    recognition.current = r;
    setListening(true);
  }

  function say(text) {
    if (!speakNext.current || !text) return;
    speakNext.current = false;
    const speech = new SpeechSynthesisUtterance(text.replaceAll("₹", "rupees "));
    speech.lang = "en-IN";
    window.speechSynthesis.speak(speech);
  }

  return { supported: Boolean(Recognition), listening, toggle, say };
}

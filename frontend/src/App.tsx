import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import Studio from "./pages/Studio";
import Voices from "./pages/Voices";
import Dialogues from "./pages/Dialogues";
import DialogueEditor from "./pages/DialogueEditor";
import History from "./pages/History";
import System from "./pages/System";
import Transcribe from "./pages/Transcribe";

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<Layout />}>
          <Route path="/" element={<Studio />} />
          <Route path="/voices" element={<Voices />} />
          <Route path="/dialogues" element={<Dialogues />} />
          <Route path="/dialogues/:id" element={<DialogueEditor />} />
          <Route path="/history" element={<History />} />
          <Route path="/transcribe" element={<Transcribe />} />
          <Route path="/system" element={<System />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}

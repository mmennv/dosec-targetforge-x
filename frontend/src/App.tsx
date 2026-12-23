import { Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { Dashboard } from "./pages/Dashboard";
import { NewInvestigation } from "./pages/NewInvestigation";
import { ProviderManagement } from "./pages/ProviderManagement";
import { InvestigationDetail } from "./pages/InvestigationDetail";
import { Profile } from "./pages/Profile";
import { MediaGallery } from "./pages/MediaGallery";
import { Posts } from "./pages/Posts";
import { Conversations } from "./pages/Conversations";
import { NetworkIntelligence } from "./pages/NetworkIntelligence";
import { Evidence } from "./pages/Evidence";
import { Explorer } from "./pages/Explorer";
import { Reports } from "./pages/Reports";

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="/new" element={<NewInvestigation />} />
        <Route path="/providers" element={<ProviderManagement />} />
        <Route path="/investigations/:investigationId">
          <Route index element={<Navigate to="detail" replace />} />
          <Route path="explorer" element={<Explorer />} />
          <Route path="detail" element={<InvestigationDetail />} />
          <Route path="profile" element={<Profile />} />
          <Route path="media" element={<MediaGallery />} />
          <Route path="posts" element={<Posts />} />
          <Route path="conversations" element={<Conversations />} />
          <Route path="network" element={<NetworkIntelligence />} />
          <Route path="evidence" element={<Evidence />} />
          <Route path="reports" element={<Reports />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

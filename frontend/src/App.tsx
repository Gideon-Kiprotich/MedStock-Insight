import { ScenarioAnalysisPage } from './pages/ScenarioAnalysisPage';
import { DecisionAnalyticsPage } from './pages/DecisionAnalyticsPage';
import React, { useState } from 'react';
import { AuthProvider, useAuth } from './context/AuthContext';
import { LoginPage } from './pages/LoginPage';
import { DashboardPage } from './pages/DashboardPage';
import { MedicinesPage } from './pages/MedicinesPage';
import { MedicineDetailPage } from './pages/MedicineDetailPage';
import { StockoutRiskPage } from './pages/StockoutRiskPage';
import { AlertsPage } from './pages/AlertsPage';
import { RedistributionPage } from './pages/RedistributionPage';
import { TransferTrackingPage } from './pages/TransferTrackingPage';
import { OrdersPage, type OrderPrefill } from './pages/OrdersPage';
import { InventoryPage } from './pages/InventoryPage';
import { BatchesPage } from './pages/BatchesPage';
import { ForecastsPage } from './pages/ForecastsPage';
import { FacilitiesPage } from './pages/FacilitiesPage';
import { UsersPage } from './pages/UsersPage';
import { AuditTrailPage } from './pages/AuditTrailPage';
import { ConsumptionLogPage } from './pages/ConsumptionLogPage';
import { SystemSettingsPage } from './pages/SystemSettingsPage';
import { Navbar } from './components/layout/Navbar';
import { Sidebar } from './components/layout/Sidebar';
import { DemonstrationBanner } from './components/common/DemonstrationBanner';
import { canViewPage } from './utils/access';

const MainApp: React.FC = () => {
  const { isAuthenticated, isLoading, user, token } = useAuth();
  const [currentTab, setCurrentTab] = useState('dashboard');
  const [selectedMedicineId, setSelectedMedicineId] = useState<string | null>(null);
  const [transferTargetRecId, setTransferTargetRecId] = useState<string | undefined>(undefined);
  const [orderPrefill, setOrderPrefill] = useState<OrderPrefill | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);

  if (isLoading && token) {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-100 flex items-center justify-center">
        <div className="text-center space-y-3">
          <div className="w-10 h-10 border-4 border-cyan-500 border-t-transparent rounded-full animate-spin mx-auto"></div>
          <p className="text-xs text-slate-400 font-medium">Loading MedStock Insight...</p>
        </div>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <LoginPage />;
  }

  const effectiveTab = canViewPage(user?.role.code, currentTab) ? currentTab : 'dashboard';

  const handleNavigate = (tab: string, param?: string) => {
    setMenuOpen(false);
    if (!canViewPage(user?.role.code, tab)) {
      setCurrentTab('dashboard');
      return;
    }
    if (tab === 'medicine-detail' && param) {
      setSelectedMedicineId(param);
      setCurrentTab('medicine-detail');
    } else if (tab === 'transfers' && param) {
      setTransferTargetRecId(param);
      setCurrentTab('transfers');
    } else if (tab === 'orders') {
      setOrderPrefill(null);
      setCurrentTab('orders');
    } else {
      setCurrentTab(tab);
    }
  };

  const handleCreateOrderFromRisk = (prefill: OrderPrefill) => {
    setOrderPrefill(prefill);
    setCurrentTab('orders');
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-800 flex flex-col font-sans antialiased">
      <DemonstrationBanner />
      <Navbar onMenuToggle={() => setMenuOpen((open) => !open)} />

      <div className="flex flex-1 min-h-0">
        {menuOpen && <button className="fixed inset-0 bg-slate-950/50 z-30 lg:hidden" aria-label="Close navigation" onClick={() => setMenuOpen(false)} />}
        <div className={`${menuOpen ? 'translate-x-0' : '-translate-x-full'} fixed inset-y-0 left-0 top-16 z-40 transition-transform lg:sticky lg:top-16 lg:translate-x-0 lg:h-[calc(100vh-4rem)]`}>
          <Sidebar currentTab={effectiveTab} onTabChange={handleNavigate} />
        </div>

        <main className="workspace min-w-0 flex-1 bg-slate-50">
          {effectiveTab === 'dashboard' && <DashboardPage onNavigate={handleNavigate} />}

          {effectiveTab === 'inventory' && <InventoryPage />}

          {effectiveTab === 'batches' && <BatchesPage />}

          {effectiveTab === 'medicines' && (
            <MedicinesPage
              onSelectMedicine={(id) => {
                setSelectedMedicineId(id);
                setCurrentTab('medicine-detail');
              }}
            />
          )}

          {effectiveTab === 'medicine-detail' && selectedMedicineId && (
            <MedicineDetailPage
              medicineId={selectedMedicineId}
              onBack={() => setCurrentTab('medicines')}
            />
          )}

          {effectiveTab === 'forecasts' && <ForecastsPage />}

          {effectiveTab === 'scenario' && <ScenarioAnalysisPage />}

          {effectiveTab === 'risk' && <StockoutRiskPage onCreateOrder={handleCreateOrderFromRisk} />}

          {effectiveTab === 'alerts' && <AlertsPage onNavigate={handleNavigate} />}

          {effectiveTab === 'orders' && (
            <OrdersPage
              initialPrefill={orderPrefill}
              onPrefillConsumed={() => setOrderPrefill(null)}
            />
          )}

          {effectiveTab === 'redistribution' && (
            <RedistributionPage
              onNavigateToTransfer={(recId) => handleNavigate('transfers', recId)}
            />
          )}

          {effectiveTab === 'transfers' && (
            <TransferTrackingPage initialRecommendationId={transferTargetRecId} userRole={user?.role.code} receivingFacilityId={user?.facility_id || undefined} />
          )}

          {effectiveTab === 'facilities' && <FacilitiesPage />}

          {effectiveTab === 'audit' && <AuditTrailPage />}

          {effectiveTab === 'consumption' && <ConsumptionLogPage />}

          {effectiveTab === 'reports' && <DecisionAnalyticsPage />}

          {effectiveTab === 'users' && <UsersPage />}

          {effectiveTab === 'settings' && <SystemSettingsPage />}
        </main>
      </div>
    </div>
  );
};

const SessionApp: React.FC = () => {
  const { user, isAuthenticated } = useAuth();
  return <MainApp key={isAuthenticated ? user?.id : 'anonymous'} />;
};

export function App() {
  return (
    <AuthProvider>
      <SessionApp />
    </AuthProvider>
  );
}

export default App;

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import '@testing-library/jest-dom/vitest';
import { InventoryPage } from '../pages/InventoryPage';
import { ForecastsPage } from '../pages/ForecastsPage';
import { StockoutRiskPage } from '../pages/StockoutRiskPage';
import { ScenarioAnalysisPage } from '../pages/ScenarioAnalysisPage';
import { MedicineDetailPage } from '../pages/MedicineDetailPage';
import { DashboardPage } from '../pages/DashboardPage';
import { Sidebar } from '../components/layout/Sidebar';
import { api } from '../api/client';
import { useAuth } from '../context/AuthContext';
import type { User } from '../types/api';

vi.mock('../api/client', () => ({
  api: {
    getFacilities: vi.fn(),
    getMedicines: vi.fn(),
    getInventoryBalances: vi.fn(),
    getInventoryTransactions: vi.fn(),
    createTransaction: vi.fn(),
    getForecastRuns: vi.fn(),
    getForecastSummary: vi.fn(),
    getForecastEvaluation: vi.fn(),
    getAggregateEvaluation: vi.fn(),
    runAggregateEvaluation: vi.fn(),
    getForecastExplanation: vi.fn(),
    getModels: vi.fn(),
    getSettings: vi.fn(),
    getRiskAssessments: vi.fn(),
    getRiskExplanation: vi.fn(),
    getMedicine: vi.fn(),
    simulateScenario: vi.fn(),
    replayScenario: vi.fn(),
    getDashboard: vi.fn(),
    generateForecast: vi.fn(),
  },
}));

vi.mock('../context/AuthContext', () => ({
  useAuth: vi.fn(),
}));

vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  LineChart: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  ComposedChart: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  CartesianGrid: () => null,
  XAxis: () => null,
  YAxis: () => null,
  Tooltip: () => null,
  Legend: () => null,
  Line: () => null,
  ReferenceLine: () => null,
}));

const facilities = [
  { id: 'fac-1', code: 'F1', name: 'Own Facility', transfer_eligible: true, is_active: true, created_at: '' },
  { id: 'fac-2', code: 'F2', name: 'Other Facility', transfer_eligible: true, is_active: true, created_at: '' },
  { id: 'fac-3', code: 'F3', name: 'Third Facility', transfer_eligible: true, is_active: true, created_at: '' },
];
const facilityIds = facilities.map((facility) => facility.id);
const allFacilityIds = [...facilityIds];

const medicine = {
  id: 'med-1',
  code: 'M1',
  generic_name: 'Amoxicillin',
  strength: '500 mg',
  dosage_form: 'Capsule',
  unit_of_measure: 'capsules',
  level_of_use: 'Primary',
  is_active: true,
  created_at: '',
};

const forecastRun = {
  id: 'run-1',
  facility_id: 'fac-1',
  medicine_id: 'med-1',
  model_version_id: 'model-1',
  forecast_start_date: '2026-12-29',
  horizon_days: 14,
  generated_at: '2026-12-28T10:00:00Z',
  status: 'COMPLETED',
};

const aggregateDashboard = {
  summary: {
    facilities_count: 3,
    medicines_tracked: 1,
    active_stockouts: 0,
    critical_risk_count: 0,
    high_risk_count: 0,
    medium_risk_count: 0,
    low_risk_count: 0,
    pending_redistribution_count: 0,
    in_transit_transfer_count: 0,
    inventory_health: { healthy_count: 1, at_risk_count: 0, stockout_count: 0, not_assessed_count: 0 },
    data_timestamp: '2026-12-28T10:00:00Z',
  },
  risk_worklist: [],
  redistribution_queue: [],
  recent_transfers: [],
  facility_summaries: [],
};

const baseUser = {
  id: 'usr-base',
  email: 'user@test.example',
  full_name: 'Test User',
  is_active: true,
  created_at: '2026-01-01T00:00:00Z',
};

const officer: User = {
  ...baseUser,
  id: 'usr-officer',
  facility_id: 'fac-1',
  role: { id: 'r-3', code: 'INVENTORY_OFFICER', name: 'Inventory Officer' },
};

const manager: User = {
  ...baseUser,
  id: 'usr-manager',
  role: { id: 'r-2', code: 'SUPPLY_CHAIN_MANAGER', name: 'Supply Chain Manager' },
};

const admin: User = {
  ...baseUser,
  id: 'usr-admin',
  role: { id: 'r-1', code: 'ADMINISTRATOR', name: 'Administrator' },
};

function setUser(user: User) {
  vi.mocked(useAuth).mockReturnValue({ user } as never);
}

function facilitySelects(root: HTMLElement) {
  return Array.from(root.querySelectorAll('select'))
    .map((select) => ({
      select,
      values: Array.from(select.options)
        .map((option) => option.value)
        .filter((value) => facilityIds.includes(value)),
    }))
    .filter((entry) => entry.values.length > 0);
}

function expectOnlyOwnFacilitySelect(root: HTMLElement, requireSelector = true) {
  const selects = facilitySelects(root);
  if (requireSelector) expect(selects.length).toBeGreaterThan(0);
  for (const { select, values } of selects) {
    expect(values.every((value) => value === 'fac-1')).toBe(true);
    expect(select.value).toBe('fac-1');
  }
}

function expectSelectOfferingAllFacilities(root: HTMLElement) {
  const selects = facilitySelects(root);
  expect(
    selects.some(({ values }) => allFacilityIds.every((id) => values.includes(id))),
  ).toBe(true);
}

beforeEach(() => {
  cleanup();
  vi.resetAllMocks();
  setUser(officer);
  vi.mocked(api.getFacilities).mockResolvedValue({
    data: facilities,
    pagination: { page: 1, page_size: 50, total: facilities.length, total_pages: 1 },
  } as never);
  vi.mocked(api.getMedicines).mockResolvedValue({
    data: [medicine],
    pagination: { page: 1, page_size: 200, total: 1, total_pages: 1 },
  } as never);
  vi.mocked(api.getInventoryBalances).mockResolvedValue({
    data: [],
    pagination: { page: 1, page_size: 200, total: 0, total_pages: 1 },
  } as never);
  vi.mocked(api.getInventoryTransactions).mockResolvedValue({
    data: [],
    pagination: { page: 1, page_size: 25, total: 0, total_pages: 1 },
  } as never);
  vi.mocked(api.getForecastRuns).mockResolvedValue({
    data: [forecastRun],
    pagination: { page: 1, page_size: 25, total: 1, total_pages: 1 },
  } as never);
  vi.mocked(api.getForecastSummary).mockResolvedValue({
    run: forecastRun,
    points: [],
  } as never);
  vi.mocked(api.getForecastEvaluation).mockResolvedValue({
    start_date: '2026-07-03',
    end_date: '2026-09-30',
    evaluated_series: 0,
    methodology: 'Temporal holdout.',
    data_note: 'Synthetic data.',
    results: [],
  } as never);
  vi.mocked(api.getAggregateEvaluation).mockResolvedValue(null);
  vi.mocked(api.getForecastExplanation).mockResolvedValue({
    model: 'Moving Average',
    training_start: '2026-07-03',
    training_end: '2026-09-30',
    training_observations: 90,
    features: [],
    note: 'Synthetic explanation.',
  } as never);
  vi.mocked(api.getModels).mockResolvedValue([]);
  vi.mocked(api.getSettings).mockResolvedValue(null);
  vi.mocked(api.getRiskAssessments).mockResolvedValue({
    data: [],
    pagination: { page: 1, page_size: 50, total: 0, total_pages: 1 },
  } as never);
  vi.mocked(api.getMedicine).mockResolvedValue(medicine as never);
  vi.mocked(api.getDashboard).mockResolvedValue(aggregateDashboard as never);
});

afterEach(() => cleanup());

describe('Officer facility scoping', () => {
  it('offers an officer only their own facility on facility-scoped pages', async () => {
    setUser(officer);

    let view = render(<InventoryPage />);
    await screen.findByRole('option', { name: 'Own Facility' });
    expectOnlyOwnFacilitySelect(view.container);
    fireEvent.click(screen.getByRole('button', { name: /Record Inventory Transaction/i }));
    const inventoryForm = screen.getByRole('form', { name: 'Record inventory transaction form' });
    expectOnlyOwnFacilitySelect(inventoryForm);
    cleanup();

    view = render(<ForecastsPage />);
    await screen.findByText(/Forecast Runs \(1\)/);
    expectOnlyOwnFacilitySelect(view.container, false);
    cleanup();

    view = render(<StockoutRiskPage />);
    await screen.findByRole('option', { name: 'Own Facility' });
    expectOnlyOwnFacilitySelect(view.container);
    cleanup();

    view = render(<ScenarioAnalysisPage />);
    await screen.findByRole('combobox', { name: 'Facility' });
    expectOnlyOwnFacilitySelect(view.container);
    cleanup();

    view = render(<MedicineDetailPage medicineId="med-1" onBack={vi.fn()} />);
    await screen.findByRole('option', { name: /Own Facility/ });
    expectOnlyOwnFacilitySelect(view.container);
  });

  it('shows a manager all facilities on facility-scoped pages', async () => {
    setUser(manager);

    let view = render(<InventoryPage />);
    await screen.findByRole('option', { name: 'Third Facility' });
    expectSelectOfferingAllFacilities(view.container);
    cleanup();

    view = render(<ForecastsPage />);
    await screen.findByRole('combobox', { name: 'Evaluation facility' });
    expectSelectOfferingAllFacilities(view.container);
    cleanup();

    view = render(<StockoutRiskPage />);
    await screen.findByRole('option', { name: 'Third Facility' });
    expectSelectOfferingAllFacilities(view.container);
    cleanup();

    view = render(<ScenarioAnalysisPage />);
    await screen.findByRole('combobox', { name: 'Facility' });
    expectSelectOfferingAllFacilities(view.container);
    cleanup();

    view = render(<MedicineDetailPage medicineId="med-1" onBack={vi.fn()} />);
    await screen.findByRole('option', { name: /Third Facility/ });
    expectSelectOfferingAllFacilities(view.container);
  });
});

describe('Sidebar page access', () => {
  it('hides Decision Analytics and User Management from officers', () => {
    setUser(officer);
    render(<Sidebar currentTab="dashboard" onTabChange={vi.fn()} />);
    expect(screen.queryByText('Decision Analytics')).not.toBeInTheDocument();
    expect(screen.queryByText('User Management')).not.toBeInTheDocument();
  });

  it('keeps Decision Analytics but hides User Management from managers', () => {
    setUser(manager);
    render(<Sidebar currentTab="dashboard" onTabChange={vi.fn()} />);
    expect(screen.getByText('Decision Analytics')).toBeInTheDocument();
    expect(screen.queryByText('User Management')).not.toBeInTheDocument();
  });

  it('shows Decision Analytics and User Management to administrators', () => {
    setUser(admin);
    render(<Sidebar currentTab="dashboard" onTabChange={vi.fn()} />);
    expect(screen.getByText('Decision Analytics')).toBeInTheDocument();
    expect(screen.getByText('User Management')).toBeInTheDocument();
  });
});

describe('Officer evaluation visibility', () => {
  it('makes no forecast-evaluation calls on Forecasts', async () => {
    setUser(officer);
    render(<ForecastsPage />);
    await screen.findByText(/Forecast Runs \(1\)/);
    await waitFor(() => expect(api.getForecastSummary).toHaveBeenCalled());
    expect(api.getForecastEvaluation).not.toHaveBeenCalled();
    expect(api.getAggregateEvaluation).not.toHaveBeenCalled();
    expect(screen.queryByRole('region', { name: 'Forecast Evaluation' })).not.toBeInTheDocument();
    expect(screen.queryByText('Aggregate Forecast Evaluation')).not.toBeInTheDocument();
  });

  it('makes no aggregate evaluation call on Dashboard', async () => {
    setUser(officer);
    render(<DashboardPage onNavigate={vi.fn()} />);
    await screen.findByText('Operational Control Dashboard');
    expect(api.getAggregateEvaluation).not.toHaveBeenCalled();
    expect(screen.queryByText('Forecasting performance')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /View Decision Analytics/i })).not.toBeInTheDocument();
  });
});

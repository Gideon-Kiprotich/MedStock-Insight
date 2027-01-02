import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { AlertsPage } from '../pages/AlertsPage';
import { Sidebar } from '../components/layout/Sidebar';
import { DashboardPage } from '../pages/DashboardPage';
import { api } from '../api/client';
import { useAuth } from '../context/AuthContext';
import type { Alert, User } from '../types/api';

vi.mock('../api/client', () => ({
  api: {
    getAlerts: vi.fn(),
    getOpenAlertCount: vi.fn(),
    acknowledgeAlert: vi.fn(),
    acknowledgeAllAlerts: vi.fn(),
    getFacilities: vi.fn(),
    getDashboard: vi.fn(),
    getAggregateEvaluation: vi.fn(),
  },
}));

vi.mock('../context/AuthContext', () => ({ useAuth: vi.fn() }));

const baseUser = {
  id: 'usr-base',
  email: 'user@test.example',
  full_name: 'Test User',
  is_active: true,
  created_at: '2026-01-01T00:00:00Z',
};

const admin: User = {
  ...baseUser,
  id: 'usr-admin',
  role: { id: 'r-1', code: 'ADMINISTRATOR', name: 'Administrator' },
};

const officer: User = {
  ...baseUser,
  id: 'usr-officer',
  facility_id: 'fac-1',
  role: { id: 'r-3', code: 'INVENTORY_OFFICER', name: 'Inventory Officer' },
};

const facilities = [
  { id: 'fac-1', code: 'F1', name: 'Own Facility', is_active: true, created_at: '' },
  { id: 'fac-2', code: 'F2', name: 'Other Facility', is_active: true, created_at: '' },
];

function makeAlert(overrides: Partial<Alert> = {}): Alert {
  return {
    id: 'alert-1',
    alert_type: 'EXPIRY',
    severity: 'HIGH',
    status: 'OPEN',
    facility_id: 'fac-1',
    facility_name: 'Own Facility',
    medicine_id: 'med-1',
    medicine_name: 'Paracetamol 500 mg Tablet',
    batch_id: 'batch-1',
    batch_number: 'B-1',
    expiry_date: '2027-01-01',
    subject_key: 'batch-1',
    reasons: [{ code: 'BATCH_EXPIRED', message: 'Batch B-1 expired on 2027-01-01' }],
    created_at: '2027-01-02T00:00:00Z',
    updated_at: '2027-01-02T00:00:00Z',
    ...overrides,
  };
}

function pageResponse(data: Alert[], overrides: Record<string, unknown> = {}) {
  return {
    data,
    pagination: {
      page: 1,
      page_size: 25,
      total: data.length,
      total_pages: 1,
      ...overrides,
    },
  } as never;
}

function setUser(user: User) {
  vi.mocked(useAuth).mockReturnValue({ user } as never);
}

beforeEach(() => {
  cleanup();
  vi.resetAllMocks();
  setUser(admin);
  vi.mocked(api.getFacilities).mockResolvedValue(pageResponse([], {
    page: 1,
    page_size: 50,
    total: facilities.length,
    total_pages: 1,
  }));
  vi.mocked(api.getOpenAlertCount).mockResolvedValue({ count: 3 } as never);
  vi.mocked(api.getAlerts).mockResolvedValue(
    pageResponse([
      makeAlert(),
      makeAlert({
        id: 'alert-2',
        alert_type: 'STOCKOUT_RISK',
        severity: 'CRITICAL',
        facility_id: 'fac-2',
        facility_name: 'Other Facility',
        batch_id: null,
        batch_number: null,
        expiry_date: null,
        medicine_name: 'Amoxicillin 250 mg Capsule',
        reasons: [{ code: 'RISK_LEVEL_CRITICAL', message: 'Latest risk assessment is CRITICAL' }],
      }),
      makeAlert({
        id: 'alert-3',
        alert_type: 'ORDER_OVERDUE',
        severity: 'HIGH',
        status: 'ACKNOWLEDGED',
        batch_id: null,
        batch_number: null,
        expiry_date: null,
        purchase_order_id: 'po-1',
        purchase_order_reference: 'PO-001',
        acknowledged_by: 'usr-officer',
        acknowledged_by_name: 'Test User',
        acknowledged_at: '2027-01-02T01:00:00Z',
        reasons: [{ code: 'ORDER_PAST_EXPECTED_DATE', message: 'Purchase order PO-001 was expected on 2027-01-01' }],
      }),
    ]),
  );
  vi.mocked(api.acknowledgeAlert).mockResolvedValue(makeAlert({ status: 'ACKNOWLEDGED' }) as never);
  vi.mocked(api.acknowledgeAllAlerts).mockResolvedValue({ acknowledged_count: 2 } as never);
  vi.mocked(api.getAggregateEvaluation).mockResolvedValue(null);
  vi.mocked(api.getDashboard).mockResolvedValue({
    summary: {
      facilities_count: 2,
      medicines_tracked: 3,
      active_stockouts: 0,
      critical_risk_count: 0,
      high_risk_count: 0,
      medium_risk_count: 0,
      low_risk_count: 0,
      pending_redistribution_count: 0,
      in_transit_transfer_count: 0,
      expired_batches_count: 0,
      expiring_soon_batches_count: 0,
      open_alerts_count: 4,
      inventory_health: { healthy_count: 1, at_risk_count: 0, stockout_count: 0 },
      data_timestamp: '2027-01-02T00:00:00Z',
    },
    risk_worklist: [],
    redistribution_queue: [],
    recent_transfers: [],
    facility_summaries: [],
  } as never);
});

afterEach(() => cleanup());

describe('Alerts page', () => {
  it('shows alert reasons, statuses, related links and sends filters', async () => {
    vi.mocked(api.getFacilities).mockResolvedValue({
      data: facilities,
      pagination: { page: 1, page_size: 50, total: 2, total_pages: 1 },
    } as never);
    render(<AlertsPage />);

    const expiryRow = (await screen.findByText('B-1')).closest('tr');
    expect(within(expiryRow!).getByText('HIGH')).toBeInTheDocument();
    expect(within(expiryRow!).getByText('OPEN')).toBeInTheDocument();
    expect(within(expiryRow!).getByText(/Batch B-1 expired/)).toBeInTheDocument();
    expect(within(expiryRow!).getByRole('link', { name: /View Batches/i })).toHaveAttribute('href', '#batches');

    const riskRow = screen.getByText(/Latest risk assessment is CRITICAL/).closest('tr');
    expect(within(riskRow!).getByRole('link', { name: /View Stockout Risk/i })).toHaveAttribute('href', '#risk');
    const orderRow = screen.getByText(/Purchase order PO-001/).closest('tr');
    expect(within(orderRow!).getByRole('link', { name: /View Orders/i })).toHaveAttribute('href', '#orders');
    expect(within(orderRow!).getByText(/Acknowledged by Test User/)).toBeInTheDocument();
    expect(within(orderRow!).getByText('Paracetamol 500 mg Tablet')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Type filter'), { target: { value: 'EXPIRY' } });
    fireEvent.change(screen.getByLabelText('Severity filter'), { target: { value: 'HIGH' } });
    fireEvent.change(screen.getByLabelText('Status filter'), { target: { value: 'OPEN' } });
    fireEvent.change(screen.getByLabelText('Facility filter'), { target: { value: 'fac-2' } });

    await waitFor(() => {
      const lastCall = vi.mocked(api.getAlerts).mock.calls.at(-1)?.[0];
      expect(lastCall).toEqual(
        expect.objectContaining({
          type: 'EXPIRY',
          severity: 'HIGH',
          status: 'OPEN',
          facility_id: 'fac-2',
          page: 1,
        }),
      );
    });
  });

  it('acknowledges a single alert and all alerts matching filters', async () => {
    const onNavigate = vi.fn();
    render(<AlertsPage onNavigate={onNavigate} />);
    const row = (await screen.findByText('B-1')).closest('tr');
    fireEvent.click(within(row!).getByRole('button', { name: 'Acknowledge' }));
    await waitFor(() => expect(api.acknowledgeAlert).toHaveBeenCalledWith('alert-1'));

    fireEvent.change(screen.getByLabelText('Type filter'), { target: { value: 'EXPIRY' } });
    await waitFor(() =>
      expect(api.getAlerts).toHaveBeenCalledWith(expect.objectContaining({ type: 'EXPIRY' })),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Acknowledge all' }));
    await waitFor(() =>
      expect(api.acknowledgeAllAlerts).toHaveBeenCalledWith(
        expect.objectContaining({ type: 'EXPIRY' }),
      ),
    );
  });

  it('limits officers to their own facility', async () => {
    setUser(officer);
    vi.mocked(api.getFacilities).mockResolvedValue({
      data: facilities,
      pagination: { page: 1, page_size: 50, total: 2, total_pages: 1 },
    } as never);
    render(<AlertsPage />);
    await screen.findByText('B-1');
    await waitFor(() =>
      expect(api.getAlerts).toHaveBeenCalledWith(expect.objectContaining({ facility_id: 'fac-1' })),
    );
    const select = screen.getByLabelText('Facility filter') as HTMLSelectElement;
    expect(Array.from(select.options).map((option) => option.value)).toEqual(['fac-1']);
  });
});

describe('Alerts navigation and dashboard count', () => {
  it('adds Alerts with an open-count badge to the sidebar', async () => {
    const onTabChange = vi.fn();
    render(<Sidebar currentTab="dashboard" onTabChange={onTabChange} />);
    await waitFor(() => expect(screen.getByText('3')).toBeInTheDocument());
    const button = screen.getByRole('button', { name: 'Alerts' });
    expect(button).toBeInTheDocument();
    fireEvent.click(button);
    expect(onTabChange).toHaveBeenCalledWith('alerts');
  });

  it('lowers the sidebar open-count badge immediately after acknowledging an alert', async () => {
    vi.mocked(api.getOpenAlertCount)
      .mockResolvedValueOnce({ count: 2 } as never)
      .mockResolvedValue({ count: 1 } as never);
    render(
      <>
        <Sidebar currentTab="alerts" onTabChange={vi.fn()} />
        <AlertsPage />
      </>,
    );
    const alertsButton = screen.getByRole('button', { name: 'Alerts' });
    await waitFor(() => expect(within(alertsButton).getByText('2')).toBeInTheDocument());
    const row = (await screen.findByText('B-1')).closest('tr');
    fireEvent.click(within(row!).getByRole('button', { name: 'Acknowledge' }));
    await waitFor(() => expect(api.acknowledgeAlert).toHaveBeenCalledWith('alert-1'));
    await waitFor(() => expect(within(alertsButton).getByText('1')).toBeInTheDocument());
  });

  it('shows the open alert count on the dashboard and navigates to alerts', async () => {
    const onNavigate = vi.fn();
    render(<DashboardPage onNavigate={onNavigate} />);
    const card = await screen.findByRole('button', { name: /Open alerts/i });
    expect(card).toHaveTextContent('4');
    fireEvent.click(card);
    expect(onNavigate).toHaveBeenCalledWith('alerts');
  });
});

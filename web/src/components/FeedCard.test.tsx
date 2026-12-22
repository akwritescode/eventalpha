import { fireEvent, render, screen } from '@testing-library/react';
import { FeedItem } from '../api';
import { COVERAGE_COMPONENT, FeedCard } from './FeedCard';

const signal = (components: Record<string, number | null>, confidence: number): FeedItem => ({
  id: 'signal:1',
  type: 'signal',
  label: 'Signal',
  occurredAt: '2026-11-13T21:45:00Z',
  timeKnown: true,
  title: 'SPX overnight news pressure',
  summary: null,
  url: null,
  sourceLine: 'EventAlpha',
  tickers: [],
  classification: null,
  facts: [],
  macro: null,
  signal: { signalType: 'spx_overnight', score: 0.2, confidence, contributors: [], contributingEvents: 3, components },
});

const show = (item: FeedItem) => render(<FeedCard item={item} related={{ companies: [], events: [] }} fresh={false} onJump={() => {}} />);

it('labels v2 confidence as selected-universe coverage and shows the coverage component as a percentage', () => {
  show(signal({ 'News pressure': 0.2, 'Observed news tone': 0.5, [COVERAGE_COMPONENT]: 0.4 }, 0.4));
  expect(screen.getByText('Coverage of selected universe 40%')).toBeInTheDocument();
  expect(screen.queryByText(/^Confidence/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByText('Details'));
  expect(screen.getByText(`${COVERAGE_COMPONENT}:`, { exact: false })).toHaveTextContent(`${COVERAGE_COMPONENT}: 40%`);
  expect(screen.getByText('News pressure:', { exact: false })).toHaveTextContent('News pressure: 0.20');
});

it('keeps the Confidence label for legacy signals', () => {
  show(signal({ Sentiment: 0.3 }, 0.62));
  expect(screen.getByText('Confidence 62%')).toBeInTheDocument();
  expect(screen.queryByText(/Coverage of selected universe/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByText('Details'));
  expect(screen.getByText('Sentiment:', { exact: false })).toHaveTextContent('Sentiment: 0.30');
});

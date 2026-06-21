/**
 * A2UI v0.9 Custom Components for Looker Integration.
 * Implements Canvas, WebFrameUrl, and Chart (using Chart.js) natively.
 */

import { html, css, nothing } from "lit";
import { customElement } from "lit/decorators.js";
import { createRef, ref, type Ref } from "lit/directives/ref.js";
import { A2uiLitElement, A2uiController } from "@a2ui/lit/v0_9";
import {
  Catalog,
  ChildListSchema,
  DynamicStringSchema,
  DataBindingSchema,
} from "@a2ui/web_core/v0_9";
import { basicCatalog } from "@a2ui/lit/v0_9";
import { BASIC_FUNCTIONS } from "@a2ui/web_core/v0_9/basic_catalog";
import { z } from "zod";
import {
  Chart as ChartJS,
  ArcElement,
  BarElement,
  LineElement,
  PointElement,
  BarController,
  DoughnutController,
  PieController,
  LineController,
  CategoryScale,
  LinearScale,
  Tooltip,
  Legend,
  Title,
  type ChartConfiguration,
} from "chart.js";

// Register Chart.js modules
ChartJS.register(
  BarController,
  PieController,
  DoughnutController,
  LineController,
  ArcElement,
  BarElement,
  LineElement,
  PointElement,
  CategoryScale,
  LinearScale,
  Tooltip,
  Legend,
  Title,
);

const PALETTE = [
  "#4285f4", "#ea4335", "#fbbc04", "#34a853",
  "#a142f4", "#ff6d01", "#46bdc6", "#ab47bc",
  "#7cb342", "#fb8c00", "#5e35b1", "#26a69a",
];

// ---------------------------------------------------------------------------
// 1. Canvas Component
// ---------------------------------------------------------------------------
export const CanvasApi = {
  name: "Canvas",
  schema: z.object({
    component: z.literal("Canvas"),
    children: ChildListSchema.describe("Child component IDs"),
  }).strict()
};

@customElement("a2ui-looker-canvas")
export class A2uiCanvasElement extends A2uiLitElement<any> {
  static override styles = css`
    :host {
      display: flex;
      flex-direction: column;
      width: 100%;
      gap: var(--a2ui-spacing-m, 12px);
    }
  `;

  createController() {
    return new A2uiController(this, CanvasApi);
  }

  render() {
    const props = this.controller.props;
    if (!props) return nothing;
    const children = Array.isArray(props.children) ? props.children : [];
    return html`
      ${children.map((child) => html`${this.renderNode(child)}`)}
    `;
  }
}

export const A2uiCanvas = {
  ...CanvasApi,
  tagName: "a2ui-looker-canvas",
};

// ---------------------------------------------------------------------------
// 2. WebFrameUrl Component
// ---------------------------------------------------------------------------
export const WebFrameUrlApi = {
  name: "WebFrameUrl",
  schema: z.object({
    component: z.literal("WebFrameUrl"),
    url: DynamicStringSchema.describe("The URL to embed in the iframe"),
  }).strict()
};

@customElement("a2ui-looker-web-frame-url")
export class A2uiWebFrameUrlElement extends A2uiLitElement<any> {
  static override styles = css`
    :host {
      display: block;
      width: 100%;
      height: 600px;
      border-radius: 12px;
      overflow: hidden;
      border: 1px solid var(--ge-border, #dadce0);
      background: var(--ge-bg, #ffffff);
    }
    iframe {
      width: 100%;
      height: 100%;
      border: none;
    }
  `;

  createController() {
    return new A2uiController(this, WebFrameUrlApi);
  }

  render() {
    const props = this.controller.props;
    if (!props) return nothing;
    return html`
      <iframe src=${props.url} frameborder="0"></iframe>
    `;
  }
}

export const A2uiWebFrameUrl = {
  ...WebFrameUrlApi,
  tagName: "a2ui-looker-web-frame-url",
};

// ---------------------------------------------------------------------------
// 3. Chart Component
// ---------------------------------------------------------------------------
export const ChartApi = {
  name: "Chart",
  schema: z.object({
    component: z.literal("Chart"),
    type: z.enum(["doughnut", "pie", "bar", "line"]),
    title: DynamicStringSchema.optional(),
    chartData: z.union([
      z.array(z.object({
        label: z.string(),
        value: z.number(),
      })),
      DataBindingSchema
    ]).describe("Chart data items"),
  }).strict()
};

@customElement("a2ui-looker-chart")
export class A2uiChartElement extends A2uiLitElement<any> {
  static override styles = css`
    :host {
      display: block;
      width: 100%;
    }
    .wrap {
      position: relative;
      width: 100%;
      height: 320px;
    }
    canvas {
      width: 100% !important;
      height: 100% !important;
    }
    .empty {
      padding: 24px;
      text-align: center;
      color: var(--ge-text-muted, #5f6368);
      font-size: 13px;
    }
  `;

  #canvasRef: Ref<HTMLCanvasElement> = createRef();
  #chart: ChartJS | null = null;
  #lastSignature = "";

  createController() {
    return new A2uiController(this, ChartApi);
  }

  render() {
    const props = this.controller.props;
    if (!props) return nothing;
    const items = Array.isArray(props.chartData) ? props.chartData : [];
    if (items.length === 0) {
      return html`<div class="empty">No data to chart yet.</div>`;
    }
    return html`
      <div class="wrap">
        <canvas ${ref(this.#canvasRef)}></canvas>
      </div>
    `;
  }

  override updated(changedProperties: any) {
    super.updated(changedProperties);
    const props = this.controller.props;
    if (!props) return;

    const canvas = this.#canvasRef.value;
    if (!canvas) return;

    const items = Array.isArray(props.chartData) ? props.chartData : [];
    if (items.length === 0) {
      this.#destroyChart();
      return;
    }

    const sig = JSON.stringify({ type: props.type, title: props.title, items });
    if (sig === this.#lastSignature && this.#chart) return;
    this.#lastSignature = sig;

    this.#destroyChart();

    const labels = items.map((d) => d.label);
    const values = items.map((d) => d.value);
    const colors = items.map((_, i) => PALETTE[i % PALETTE.length]);

    const config: ChartConfiguration =
      props.type === "bar" || props.type === "line"
        ? {
            type: props.type,
            data: {
              labels,
              datasets: [
                props.type === "line"
                  ? {
                      label: props.title || "Value",
                      data: values,
                      borderColor: PALETTE[0],
                      backgroundColor: "rgba(66, 133, 244, 0.08)",
                      borderWidth: 2.5,
                      tension: 0.15,
                      fill: true,
                      pointBackgroundColor: PALETTE[0],
                      pointHoverBackgroundColor: PALETTE[0],
                      pointRadius: 4,
                      pointHoverRadius: 6,
                    }
                  : {
                      data: values,
                      backgroundColor: colors,
                      borderWidth: 0,
                    },
              ],
            },
            options: {
              responsive: true,
              maintainAspectRatio: false,
              plugins: {
                legend: { display: false },
                title: props.title ? { display: true, text: props.title } : { display: false },
                tooltip: { enabled: true },
              },
              scales: {
                x: { grid: { display: false } },
                y: { beginAtZero: true },
              },
            },
          }
        : {
            type: props.type as "pie" | "doughnut",
            data: {
              labels,
              datasets: [
                {
                  data: values,
                  backgroundColor: colors,
                  borderWidth: 1,
                },
              ],
            },
            options: {
              responsive: true,
              maintainAspectRatio: false,
              plugins: {
                legend: { position: "right" },
                title: props.title ? { display: true, text: props.title } : { display: false },
                tooltip: { enabled: true },
              },
            },
          };

    this.#chart = new ChartJS(canvas, config);
  }

  override disconnectedCallback() {
    super.disconnectedCallback();
    this.#destroyChart();
  }

  #destroyChart() {
    if (this.#chart) {
      this.#chart.destroy();
      this.#chart = null;
    }
  }
}

export const A2uiChart = {
  ...ChartApi,
  tagName: "a2ui-looker-chart",
};

// ---------------------------------------------------------------------------
// Custom Catalog extending Basic Catalog
// ---------------------------------------------------------------------------
export const lookerCatalog = new Catalog(
  "https://github.com/user/looker-mcp-a2ui/looker_catalog_definition.json",
  [
    ...basicCatalog.components.values(),
    A2uiCanvas,
    A2uiWebFrameUrl,
    A2uiChart,
  ],
  BASIC_FUNCTIONS
);

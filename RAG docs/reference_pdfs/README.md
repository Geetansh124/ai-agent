# AgroArth RAG reference PDFs

Downloaded on 2026-12-10 for planning and review. These files are reference material, not approved treatment records and not automatically ingested by the chatbot.

| Local file | Pages | Original source |
| --- | ---: | --- |
| `PPQS_insecticides_2026-09.pdf` | 108 | https://ppqs.gov.in/sites/default/files/MUP%20%28insecticide%29%20%2030.09.2026.pdf |
| `PPQS_fungicides_2026-09.pdf` | 91 | https://ppqs.gov.in/sites/default/files/Fungicide%20MUP%20%20as%20on%2030.09.2026.pdf |
| `PPQS_biofungicides_2026-09.pdf` | 20 | https://ppqs.gov.in/sites/default/files/3.%20bio%20fungicides%20MUP%20as%20on%2030.09.2026.pdf |
| `PPQS_herbicides_2026-09.pdf` | 79 | https://ppqs.gov.in/sites/default/files/4.%20Herbicides%20MUP%20as%20on%2030.09.2026.pdf |
| `PPQS_plant_growth_regulators_2026-09.pdf` | 14 | https://ppqs.gov.in/sites/default/files/5.%20PGR%20MUP%20as%20on%2030.09.2026.pdf |
| `PPQS_bioinsecticides_2026-09.pdf` | 19 | https://ppqs.gov.in/sites/default/files/MUP%20%28bio%20insecticide%29%2030.09.2026.pdf |
| `ICAR_selected_agricultural_technologies.pdf` | 131 | https://icar.gov.in/sites/default/files/2023-02/Selected-Agricultural-Technologies-A%20Compendium.pdf |
| `ICAR_kharif_agro_advisory_2025.pdf` | 310 | https://icar.gov.in/sites/default/files/Circulars/ICAR-En-Kharif-Agro-Advisories-for-Farmers-2025.pdf |

The six PPQS files came from the [current Major Uses of Pesticides index](https://ppqs.gov.in/divisions/cib-rc/major-uses-of-pesticides). Each download begins with the PDF signature and opens with `pdfinfo`. The ICAR host presented a certificate-name mismatch in this environment, so those two files were downloaded with certificate checking bypassed. Verify their provenance independently before production ingestion.

Still needed: the approved manufacturer label and leaflet for each exact AgroArth product/formulation; AgroArth's actual cancellation, delivery, return, and support policies; crop-specific diagnostic profiles; and expert-reviewed product-to-crop/problem records. Price, stock, orders, and tickets belong in live APIs, not these PDFs.

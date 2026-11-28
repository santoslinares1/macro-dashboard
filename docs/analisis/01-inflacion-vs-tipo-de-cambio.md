# Inflación y tipo de cambio en Argentina, 2018-2025

**Pregunta.** ¿Cuánto de las devaluaciones se traslada a los precios, y con cuántos meses de demora?

Se usa solo lo que hay en la base de este proyecto: el tipo de cambio mayorista A3500 del BCRA (diario), el IPC mensual (INDEC, tomado de la serie del BCRA) y, para contrastar, el dólar blue (ArgentinaDatos, fuente no oficial). El análisis cubre enero de 2018 a diciembre de 2025: 96 meses.

**Resumen.**

- En los 96 meses, la correlación entre la inflación mensual y la variación mensual del A3500 es de 0,67. Cae a 0,51 con un mes de rezago y a 0,27 con dos.
- Una regresión de rezagos distribuidos estima que un punto de depreciación mensual se asocia con 0,63 puntos de inflación acumulados en los seis meses siguientes (0,51 si se neutralizan diciembre de 2023 y enero de 2024). Algo más de la mitad llega en el mismo mes y el siguiente.
- Ese número no es un coeficiente de traslado "puro". Cuando se agrega la inflación del mes anterior, que captura la inercia, el efecto directo del tipo de cambio cae a cerca de 0,07 en el acumulado de seis meses, y la persistencia propia de la inflación (coeficiente de 0,83) pasa a explicar casi todo. Con dos variables que se mueven juntas y se causan entre sí, los datos mensuales no alcanzan para separar bien los dos canales.
- El vínculo no es estable en el tiempo: en 2018-2019 la correlación contemporánea es de 0,37 y en 2020-2023 de 0,60.

El detalle y las salvedades están al final. Los números del texto corresponden a la base al 28/11/2026; las celdas de código se pueden volver a correr y recalculan todo.

## 1. Datos

Todo sale de `data/macro.db`. Para cada mes se calculan dos variaciones del tipo de cambio: la del **promedio mensual** del A3500 y la del **valor de fin de mes**. El IPC se mide a lo largo del mes, así que el promedio es la comparación más natural; el fin de mes se usa como chequeo.


```python
import os, sqlite3, warnings
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
import statsmodels.api as sm

warnings.filterwarnings("ignore")
plt.rcParams.update({"figure.dpi": 110, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.alpha": .25, "font.size": 10})

DB = Path(os.environ.get("MACRO_DB", Path.cwd().parent / "data" / "macro.db"))
conn = sqlite3.connect(DB)

def serie(sid):
    q = "SELECT date, value FROM observations WHERE series_id = ? ORDER BY date"
    return pd.read_sql(q, conn, params=(sid,), parse_dates=["date"]).set_index("date")["value"]

tc = serie("arg-tc-mayorista")        # A3500, ARS por USD, diaria
ipc = serie("arg-inflacion-mensual")  # IPC nacional, variación mensual en %
blue = serie("arg-dolar-blue")        # dólar blue vendedor, diaria (no oficial)
ipc.index = ipc.index + pd.offsets.MonthEnd(0)  # el IPC viene fechado el día 1: se alinea a fin de mes

mensual = pd.DataFrame({
    "inflacion": ipc,
    "dep_prom": tc.resample("ME").mean().pct_change() * 100,
    "dep_fin": tc.resample("ME").last().pct_change() * 100,
    "dep_blue": blue.resample("ME").mean().pct_change() * 100,
})
base = mensual.loc["2017-01":"2025-12"]              # desde 2017 para tener los rezagos
df = mensual.loc["2018-01":"2025-12"]                # muestra de análisis
print(f"{len(df)} meses, de {df.index[0]:%m/%Y} a {df.index[-1]:%m/%Y}; faltantes: {int(df.isna().sum().sum())}")
df.describe().round(2)
```

    96 meses, de 01/2018 a 12/2025; faltantes: 0





<div>
<style scoped>
    .dataframe tbody tr th:only-of-type {
        vertical-align: middle;
    }

    .dataframe tbody tr th {
        vertical-align: top;
    }

    .dataframe thead th {
        text-align: right;
    }
</style>
<table border="1" class="dataframe">
  <thead>
    <tr style="text-align: right;">
      <th></th>
      <th>inflacion</th>
      <th>dep_prom</th>
      <th>dep_fin</th>
      <th>dep_blue</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <th>count</th>
      <td>96.00</td>
      <td>96.00</td>
      <td>96.00</td>
      <td>96.00</td>
    </tr>
    <tr>
      <th>mean</th>
      <td>4.74</td>
      <td>5.02</td>
      <td>5.24</td>
      <td>5.03</td>
    </tr>
    <tr>
      <th>std</th>
      <td>3.73</td>
      <td>9.51</td>
      <td>13.90</td>
      <td>8.72</td>
    </tr>
    <tr>
      <th>min</th>
      <td>1.50</td>
      <td>-3.81</td>
      <td>-11.49</td>
      <td>-8.99</td>
    </tr>
    <tr>
      <th>25%</th>
      <td>2.68</td>
      <td>1.90</td>
      <td>1.21</td>
      <td>-0.02</td>
    </tr>
    <tr>
      <th>50%</th>
      <td>3.70</td>
      <td>2.84</td>
      <td>2.56</td>
      <td>3.24</td>
    </tr>
    <tr>
      <th>75%</th>
      <td>5.52</td>
      <td>5.30</td>
      <td>5.11</td>
      <td>7.52</td>
    </tr>
    <tr>
      <th>max</th>
      <td>25.50</td>
      <td>81.44</td>
      <td>124.25</td>
      <td>33.45</td>
    </tr>
  </tbody>
</table>
</div>



La inflación mensual va de 1,5 % a 25,5 % (diciembre de 2023) y la depreciación promedio mensual de -3,8 % a 81,4 % (también diciembre de 2023). Ese mes, con el salto del tipo de cambio oficial de mediados de mes, es un valor extremo que pesa mucho en cualquier estimación; más adelante se muestra qué pasa con y sin él.

## 2. Qué se ve a simple vista


```python
fig, axes = plt.subplots(2, 1, figsize=(10, 6.5), sharex=True)
for ax, lim in zip(axes, [None, (-5, 30)]):
    ax.bar(df.index, df["inflacion"], width=20, color="#2d5db8", alpha=.75, label="Inflación mensual (IPC)")
    ax.plot(df.index, df["dep_prom"], color="#d1495b", lw=1.6, label="Variación del A3500 (promedio mensual)")
    ax.yaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
    if lim: ax.set_ylim(*lim)
axes[0].set_title("Inflación mensual y variación del tipo de cambio mayorista, 2018-2025")
axes[1].set_title("Mismo gráfico, eje vertical recortado en 30 % (se pierde dic-2023: 81,4 % de depreciación)", fontsize=9)
axes[0].legend(loc="upper left", frameon=False)
fig.text(.01, .005, "Fuente: BCRA (A3500 e IPC), cálculos propios.", fontsize=8, color="gray")
plt.tight_layout(); plt.show()
```


    
![png](01-inflacion-vs-tipo-de-cambio_files/output_5_0.png)
    


Las dos series se mueven juntas en los saltos grandes (agosto de 2019 después de las PASO, diciembre de 2023) y mucho menos en los años de tipo de cambio administrado, como 2024: de febrero en adelante el A3500 subió alrededor de 2 % por mes, casi sin variación, mientras la inflación mensual bajaba de 13,2 % en febrero a 4,2 % en agosto.

La tabla anual muestra la diferencia entre ambas en acumulado. La columna "relación" es la depreciación acumulada dividida por la inflación acumulada, en términos de factores: mayor a 1 significa que el dólar mayorista subió más que los precios.


```python
fin_anual = tc.resample("YE").last()
anual = pd.DataFrame({
    "Inflación dic/dic": ((1 + df["inflacion"] / 100).groupby(df.index.year).prod() - 1) * 100,
    "A3500 dic/dic": fin_anual.pct_change().loc["2018":"2025"].set_axis(range(2018, 2026)) * 100,
})
anual["Relación (factores)"] = (1 + anual["A3500 dic/dic"] / 100) / (1 + anual["Inflación dic/dic"] / 100)
anual.round(2)
```




<div>
<style scoped>
    .dataframe tbody tr th:only-of-type {
        vertical-align: middle;
    }

    .dataframe tbody tr th {
        vertical-align: top;
    }

    .dataframe thead th {
        text-align: right;
    }
</style>
<table border="1" class="dataframe">
  <thead>
    <tr style="text-align: right;">
      <th></th>
      <th>Inflación dic/dic</th>
      <th>A3500 dic/dic</th>
      <th>Relación (factores)</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <th>2018</th>
      <td>47.64</td>
      <td>101.38</td>
      <td>1.36</td>
    </tr>
    <tr>
      <th>2019</th>
      <td>53.98</td>
      <td>58.42</td>
      <td>1.03</td>
    </tr>
    <tr>
      <th>2020</th>
      <td>36.02</td>
      <td>40.49</td>
      <td>1.03</td>
    </tr>
    <tr>
      <th>2021</th>
      <td>50.78</td>
      <td>22.11</td>
      <td>0.81</td>
    </tr>
    <tr>
      <th>2022</th>
      <td>94.75</td>
      <td>72.39</td>
      <td>0.89</td>
    </tr>
    <tr>
      <th>2023</th>
      <td>211.20</td>
      <td>356.44</td>
      <td>1.47</td>
    </tr>
    <tr>
      <th>2024</th>
      <td>117.68</td>
      <td>27.71</td>
      <td>0.59</td>
    </tr>
    <tr>
      <th>2025</th>
      <td>31.48</td>
      <td>41.35</td>
      <td>1.08</td>
    </tr>
  </tbody>
</table>
</div>



Un número de contexto: de diciembre de 2017 a diciembre de 2025 los precios se multiplicaron por 81 y el A3500 por 78. En el agregado de los ocho años el dólar mayorista subió algo menos que los precios (relación de 0,96), pero con oscilaciones grandes en el medio. La serie siguiente no es un tipo de cambio real (no incluye la inflación de los socios comerciales), pero sirve para ver cuánto del movimiento del dólar se "licuó" con inflación interna.


```python
idx_ipc = (1 + df["inflacion"] / 100).cumprod()
idx_tc = tc.resample("ME").last().loc[df.index] / tc.resample("ME").last().loc["2017-12"].iloc[0]
real = (idx_tc / idx_ipc) * 100

print(f"Precios 2018-2025: x{idx_ipc.iloc[-1]:.1f}  |  A3500: x{idx_tc.iloc[-1]:.1f}  |  relación a dic-2025: {real.iloc[-1]:.0f} (dic-2017 = 100)")
fig, ax = plt.subplots(figsize=(10, 3.8))
ax.plot(real.index, real, color="#2d5db8", lw=1.8)
ax.axhline(100, color="gray", lw=.8, ls="--")
ax.set_title("A3500 de fin de mes en pesos constantes (dic-2017 = 100, deflactado por el IPC nacional)")
ax.text(real.index[1], real.max() * .97, "Arriba de 100: el dólar mayorista subió más que los precios", fontsize=8.5, color="gray")
fig.text(.01, .005, "No ajusta por la inflación de EE.UU. ni de otros socios: no es el tipo de cambio real multilateral del BCRA.", fontsize=8, color="gray")
plt.tight_layout(); plt.show()
real.describe().round(1)
```

    Precios 2018-2025: x80.9  |  A3500: x77.7  |  relación a dic-2025: 96 (dic-2017 = 100)



    
![png](01-inflacion-vs-tipo-de-cambio_files/output_9_1.png)
    





    count     96.0
    mean     118.0
    std       21.8
    min       85.3
    25%      100.1
    50%      114.7
    75%      138.6
    max      164.7
    dtype: float64



## 3. Correlaciones con rezago

Primero lo más simple: la correlación entre la inflación del mes *t* y la depreciación del mes *t − k*. Se hace para toda la muestra y por subperíodos con regímenes cambiarios distintos (cepo y crawling peg hasta noviembre de 2023; devaluación y crawling de 2 % mensual desde diciembre de 2023). Los cortes son de calendario, no se eligieron mirando los resultados.


```python
def corr_por_rezago(d, col="dep_prom", K=6):
    return pd.Series({k: d["inflacion"].corr(base[col].shift(k).loc[d.index]) for k in range(K + 1)})

periodos = {"2018-2025 (96 m)": df, "2018-2019 (24 m)": df.loc[:"2019-12"],
            "2020-nov 2023 (47 m)": df.loc["2020-01":"2023-11"], "dic 2023-2025 (25 m)": df.loc["2023-12":]}
tabla = pd.DataFrame({n: corr_por_rezago(d) for n, d in periodos.items()})
tabla.index.name = "rezago (meses)"
display(tabla.round(2))

fig, ax = plt.subplots(figsize=(10, 3.6))
w = .2
for i, (n, c) in enumerate(tabla.items()):
    ax.bar(np.arange(7) + (i - 1.5) * w, c, width=w, label=n)
ax.set_xticks(range(7)); ax.set_xlabel("meses de rezago de la depreciación"); ax.set_ylabel("correlación")
ax.set_title("Correlación entre inflación mensual y depreciación del A3500 rezagada"); ax.legend(frameon=False, fontsize=8, ncol=2)
plt.tight_layout(); plt.show()
```


<div>
<style scoped>
    .dataframe tbody tr th:only-of-type {
        vertical-align: middle;
    }

    .dataframe tbody tr th {
        vertical-align: top;
    }

    .dataframe thead th {
        text-align: right;
    }
</style>
<table border="1" class="dataframe">
  <thead>
    <tr style="text-align: right;">
      <th></th>
      <th>2018-2025 (96 m)</th>
      <th>2018-2019 (24 m)</th>
      <th>2020-nov 2023 (47 m)</th>
      <th>dic 2023-2025 (25 m)</th>
    </tr>
    <tr>
      <th>rezago (meses)</th>
      <th></th>
      <th></th>
      <th></th>
      <th></th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <th>0</th>
      <td>0.67</td>
      <td>0.37</td>
      <td>0.60</td>
      <td>0.81</td>
    </tr>
    <tr>
      <th>1</th>
      <td>0.51</td>
      <td>0.56</td>
      <td>0.62</td>
      <td>0.56</td>
    </tr>
    <tr>
      <th>2</th>
      <td>0.27</td>
      <td>-0.05</td>
      <td>0.62</td>
      <td>0.27</td>
    </tr>
    <tr>
      <th>3</th>
      <td>0.27</td>
      <td>0.09</td>
      <td>0.73</td>
      <td>0.24</td>
    </tr>
    <tr>
      <th>4</th>
      <td>0.26</td>
      <td>0.17</td>
      <td>0.65</td>
      <td>0.27</td>
    </tr>
    <tr>
      <th>5</th>
      <td>0.14</td>
      <td>0.14</td>
      <td>0.21</td>
      <td>0.12</td>
    </tr>
    <tr>
      <th>6</th>
      <td>0.12</td>
      <td>0.17</td>
      <td>0.18</td>
      <td>0.11</td>
    </tr>
  </tbody>
</table>
</div>



    
![png](01-inflacion-vs-tipo-de-cambio_files/output_11_1.png)
    


En toda la muestra la correlación es 0,67 en el mismo mes y 0,51 con un mes de rezago, y después cae rápido. Por subperíodos el patrón es otro: en 2018-2019 el efecto se concentra en el mes 0 y el 1 (0,37 y 0,56) y se esfuma después; entre 2020 y noviembre de 2023 las correlaciones se mantienen entre 0,60 y 0,73 hasta el cuarto rezago, y desde diciembre de 2023 la del mismo mes es de 0,81. Esa persistencia no es necesariamente traslado: en un período donde la inflación y la depreciación subieron juntas y sostenidas, los dos se mueven al unísono sin que uno cause al otro. Por eso la correlación sola dice poco sobre cuánto se traslada.

## 4. Regresión de rezagos distribuidos

Se estima

> π<sub>t</sub> = α + Σ<sub>k=0..6</sub> β<sub>k</sub> · Δe<sub>t−k</sub> + ε<sub>t</sub>

con π la inflación mensual en % y Δe la variación mensual del A3500 en %. La suma de los β es el **traslado acumulado a seis meses**: puntos de inflación acumulados por cada punto de depreciación. Los errores estándar son robustos a autocorrelación y heterocedasticidad (Newey-West, 3 rezagos).

Se prueban cuatro especificaciones:

1. Muestra completa.
2. Con dos variables mudas para diciembre de 2023 y enero de 2024, los meses del salto.
3. Desde 2020.
4. Agregando la inflación del mes anterior (modelo autorregresivo, ARDL), para separar la inercia.


```python
K = 6
REZ = [f"l{k}" for k in range(K + 1)]

def ajustar(col="dep_prom", ar=False, mudas=False, desde="2018-01", hasta="2025-12"):
    X = pd.DataFrame({f"l{k}": base[col].shift(k) for k in range(K + 1)})
    if ar:
        X["pi_l1"] = base["inflacion"].shift(1)
    if mudas:
        X["d_2023_12"] = (X.index == "2023-12-31").astype(float)
        X["d_2024_01"] = (X.index == "2024-01-31").astype(float)
    d = pd.concat([base["inflacion"], X], axis=1).loc[desde:hasta].dropna()
    m = sm.OLS(d["inflacion"], sm.add_constant(d.drop(columns="inflacion"))).fit(
        cov_type="HAC", cov_kwds={"maxlags": 3})
    return m, d

def acumulado(m):
    R = np.array([1.0 if n in REZ else 0.0 for n in m.params.index])
    t = m.t_test(R)
    est, se = float(t.effect[0]), float(t.sd[0][0])
    return est, se

def largo_plazo(m):
    # multiplicador de largo plazo del ARDL: S / (1 - rho), error estándar por método delta
    S, rho = acumulado(m)[0], m.params["pi_l1"]
    g = np.array([1 / (1 - rho) if n in REZ else (S / (1 - rho) ** 2 if n == "pi_l1" else 0.0) for n in m.params.index])
    return S / (1 - rho), float(np.sqrt(g @ m.cov_params().values @ g))

specs = {
    "1. Completa": dict(),
    "2. Con mudas dic-23/ene-24": dict(mudas=True),
    "3. Desde 2020": dict(desde="2020-01"),
    "4. ARDL (agrega inflación t-1)": dict(ar=True),
    "4b. ARDL con mudas": dict(ar=True, mudas=True),
    "1'. Completa, A3500 de fin de mes": dict(col="dep_fin"),
    "1''. Completa, dólar blue": dict(col="dep_blue"),
}
modelos, filas = {}, []
for nombre, kw in specs.items():
    m, d = ajustar(**kw)
    modelos[nombre] = m
    s, se = acumulado(m)
    fila = {"modelo": nombre, "n": int(m.nobs), "R²": m.rsquared, "efecto mismo mes": m.params["l0"],
            "acumulado 0-6 m": s, "ee": se, "IC95 inf": s - 1.96 * se, "IC95 sup": s + 1.96 * se,
            "inercia (π t-1)": m.params.get("pi_l1", np.nan)}
    if "pi_l1" in m.params:
        lp, lp_se = largo_plazo(m)
        fila["largo plazo"], fila["ee lp"] = lp, lp_se
    filas.append(fila)
resumen = pd.DataFrame(filas).set_index("modelo")
resumen.round(3)
```




<div>
<style scoped>
    .dataframe tbody tr th:only-of-type {
        vertical-align: middle;
    }

    .dataframe tbody tr th {
        vertical-align: top;
    }

    .dataframe thead th {
        text-align: right;
    }
</style>
<table border="1" class="dataframe">
  <thead>
    <tr style="text-align: right;">
      <th></th>
      <th>n</th>
      <th>R²</th>
      <th>efecto mismo mes</th>
      <th>acumulado 0-6 m</th>
      <th>ee</th>
      <th>IC95 inf</th>
      <th>IC95 sup</th>
      <th>inercia (π t-1)</th>
      <th>largo plazo</th>
      <th>ee lp</th>
    </tr>
    <tr>
      <th>modelo</th>
      <th></th>
      <th></th>
      <th></th>
      <th></th>
      <th></th>
      <th></th>
      <th></th>
      <th></th>
      <th></th>
      <th></th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <th>1. Completa</th>
      <td>96</td>
      <td>0.738</td>
      <td>0.232</td>
      <td>0.626</td>
      <td>0.061</td>
      <td>0.507</td>
      <td>0.744</td>
      <td>NaN</td>
      <td>NaN</td>
      <td>NaN</td>
    </tr>
    <tr>
      <th>2. Con mudas dic-23/ene-24</th>
      <td>96</td>
      <td>0.762</td>
      <td>0.123</td>
      <td>0.514</td>
      <td>0.110</td>
      <td>0.298</td>
      <td>0.729</td>
      <td>NaN</td>
      <td>NaN</td>
      <td>NaN</td>
    </tr>
    <tr>
      <th>3. Desde 2020</th>
      <td>72</td>
      <td>0.832</td>
      <td>0.268</td>
      <td>0.658</td>
      <td>0.048</td>
      <td>0.564</td>
      <td>0.752</td>
      <td>NaN</td>
      <td>NaN</td>
      <td>NaN</td>
    </tr>
    <tr>
      <th>4. ARDL (agrega inflación t-1)</th>
      <td>96</td>
      <td>0.892</td>
      <td>0.161</td>
      <td>0.073</td>
      <td>0.039</td>
      <td>-0.004</td>
      <td>0.150</td>
      <td>0.830</td>
      <td>0.429</td>
      <td>0.162</td>
    </tr>
    <tr>
      <th>4b. ARDL con mudas</th>
      <td>96</td>
      <td>0.907</td>
      <td>0.106</td>
      <td>0.063</td>
      <td>0.053</td>
      <td>-0.041</td>
      <td>0.167</td>
      <td>0.861</td>
      <td>0.453</td>
      <td>0.351</td>
    </tr>
    <tr>
      <th>1'. Completa, A3500 de fin de mes</th>
      <td>96</td>
      <td>0.723</td>
      <td>0.152</td>
      <td>0.527</td>
      <td>0.049</td>
      <td>0.431</td>
      <td>0.622</td>
      <td>NaN</td>
      <td>NaN</td>
      <td>NaN</td>
    </tr>
    <tr>
      <th>1''. Completa, dólar blue</th>
      <td>96</td>
      <td>0.299</td>
      <td>0.056</td>
      <td>0.545</td>
      <td>0.222</td>
      <td>0.109</td>
      <td>0.980</td>
      <td>NaN</td>
      <td>NaN</td>
      <td>NaN</td>
    </tr>
  </tbody>
</table>
</div>



Lectura de la tabla:

- **Modelo 1.** 0,63 puntos de inflación acumulados en seis meses por punto de depreciación (IC 95 %: 0,51 a 0,75), con R² de 0,74. Casi 0,23 llega en el mismo mes.
- **Modelo 2.** Al sacar el peso de diciembre de 2023 y enero de 2024 el acumulado baja a 0,51 y el intervalo se ensancha (0,30 a 0,73): parte de la estimación del modelo 1 dependía de esos dos meses.
- **Modelo 3.** Desde 2020 sube a 0,66, con intervalo más angosto.
- **Modelo 4.** Con la inflación del mes anterior como regresor, la inercia (0,83) absorbe casi todo y el acumulado de seis meses cae a 0,07. El multiplicador de largo plazo del ARDL, que reacumula el efecto a través de la inercia, es de 0,43 (intervalo grande: ver tabla). Esto no dice que "el traslado sea 7 %": dice que, una vez que se controla por la inflación pasada, el tipo de cambio rezagado agrega poco, y que los datos mensuales no distinguen bien entre las dos historias.
- **Variantes de la variable.** Con el A3500 de fin de mes el acumulado es 0,53 y con el dólar blue 0,55, este último con un error estándar cuatro veces mayor y R² de 0,30 (filas 1' y 1''). El orden de magnitud se mantiene.

Hay que leer el rango 0,5 a 0,65 como un orden de magnitud para este período, no como un parámetro estructural.


```python
m1, m2 = modelos["1. Completa"], modelos["2. Con mudas dic-23/ene-24"]
fig, axes = plt.subplots(1, 2, figsize=(11, 3.8))
x = np.arange(K + 1)
for m, n, c, off in [(m1, "completa", "#2d5db8", -.1), (m2, "con mudas", "#d1495b", .1)]:
    ci = m.conf_int().loc[REZ]
    axes[0].errorbar(x + off, m.params[REZ], yerr=[m.params[REZ] - ci[0], ci[1] - m.params[REZ]], fmt="o", color=c,
                     capsize=3, label=n)
    axes[1].plot(x, m.params[REZ].cumsum(), "-o", color=c, label=n)
axes[0].axhline(0, color="gray", lw=.8); axes[0].set_title("Coeficiente por rezago (IC 95 %)")
axes[1].set_title("Traslado acumulado (suma de coeficientes)"); axes[1].axhline(0, color="gray", lw=.8)
for ax in axes: ax.set_xlabel("meses de rezago"); ax.legend(frameon=False)
plt.tight_layout(); plt.show()
```


    
![png](01-inflacion-vs-tipo-de-cambio_files/output_16_0.png)
    


Los coeficientes más grandes están en los rezagos 0 y 1 y decrecen de forma bastante suave hasta el cuarto mes. El quinto rezago es indistinguible de cero y el sexto es muy chico (0,03). El perfil se parece a lo que se espera de un traslado gradual (los precios se ajustan escalonados, con contratos y listas que se actualizan con retraso), pero también es compatible con indexación a la inflación pasada.

## 5. Estabilidad en el tiempo y causalidad en los dos sentidos

Dos chequeos que limitan lo que se puede concluir.

**¿Es estable el vínculo?** Se reestima el traslado acumulado a cuatro meses en ventanas móviles de 36 meses.


```python
def acumulado_ventana(col="dep_prom", K2=3, ventana=36):
    X = pd.DataFrame({f"l{k}": base[col].shift(k) for k in range(K2 + 1)})
    d = pd.concat([base["inflacion"], X], axis=1).loc["2018-01":"2025-12"].dropna()
    out = {}
    for i in range(ventana, len(d) + 1):
        w = d.iloc[i - ventana:i]
        m = sm.OLS(w["inflacion"], sm.add_constant(w.drop(columns="inflacion"))).fit()
        out[w.index[-1]] = m.params.drop("const").sum()
    return pd.Series(out)

rodante = acumulado_ventana()
fig, ax = plt.subplots(figsize=(10, 3.4))
ax.plot(rodante.index, rodante, color="#2d5db8", lw=1.8)
ax.axhline(0, color="gray", lw=.8)
ax.set_title("Traslado acumulado a 4 meses, ventanas móviles de 36 meses (sin errores estándar)")
plt.tight_layout(); plt.show()
print(rodante.describe().round(2).to_dict())
```


    
![png](01-inflacion-vs-tipo-de-cambio_files/output_19_0.png)
    


    {'count': 61.0, 'mean': 0.48, 'std': 0.21, 'min': 0.17, '25%': 0.21, '50%': 0.55, '75%': 0.61, 'max': 0.87}


La estimación se mueve bastante según la ventana (de 0,17 a 0,87; ver la salida de arriba). En las ventanas que terminan entre 2020 y 2022 da cerca de 0,2; sube a más de 0,5 desde fines de 2022, cuando la depreciación se acelera; alcanza 0,87 en la ventana que termina en diciembre de 2023 y después se queda entre 0,5 y 0,6. Un solo coeficiente para 2018-2025 promedia regímenes muy distintos.

**¿Quién causa a quién?** Si la inflación pasada fija expectativas y el tipo de cambio las sigue, también debería haber correlación entre la inflación de hoy y la depreciación *futura*.


```python
adelantos = pd.Series({k: df["inflacion"].corr(base["dep_prom"].shift(-k).loc[df.index]) for k in range(0, 5)})
adelantos.index.name = "depreciación adelantada (meses)"
adelantos.round(2).to_frame("correlación con la inflación de hoy")
```




<div>
<style scoped>
    .dataframe tbody tr th:only-of-type {
        vertical-align: middle;
    }

    .dataframe tbody tr th {
        vertical-align: top;
    }

    .dataframe thead th {
        text-align: right;
    }
</style>
<table border="1" class="dataframe">
  <thead>
    <tr style="text-align: right;">
      <th></th>
      <th>correlación con la inflación de hoy</th>
    </tr>
    <tr>
      <th>depreciación adelantada (meses)</th>
      <th></th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <th>0</th>
      <td>0.67</td>
    </tr>
    <tr>
      <th>1</th>
      <td>0.34</td>
    </tr>
    <tr>
      <th>2</th>
      <td>0.11</td>
    </tr>
    <tr>
      <th>3</th>
      <td>0.19</td>
    </tr>
    <tr>
      <th>4</th>
      <td>0.21</td>
    </tr>
  </tbody>
</table>
</div>



La correlación de la inflación de hoy con la depreciación del mes siguiente es de 0,34, y con la de tres y cuatro meses después es de 0,19 y 0,21. Es menor que la que tiene con la depreciación pasada (0,51 a un mes), pero no es cero, y en un esquema donde solo el tipo de cambio empujara los precios debería estar cerca de cero. La relación va, al menos en parte, en los dos sentidos: las devaluaciones empujan precios, y la inflación alta y persistente se incorpora a las expectativas de depreciación y a la fijación del tipo de cambio (en distintos períodos, vía el crawling peg o la reacción del mercado). Con esta base no se puede distinguir cuál domina.

## 6. Conclusiones y límites

Lo que se puede afirmar con estos datos:

1. Entre 2018 y 2025 la depreciación mensual del A3500 y la inflación mensual están asociadas, con una correlación de 0,67 en el mismo mes que se desvanece en pocos meses.
2. Un punto de depreciación va acompañado de unos 0,5 a 0,65 puntos de inflación acumulados en seis meses, con algo más de la mitad en los dos primeros meses. Es un orden de magnitud que depende de cuánto pesen diciembre de 2023 y enero de 2024.
3. Esa asociación no se puede leer como traslado causal: con inercia en el modelo el efecto directo del tipo de cambio es chico y poco preciso.

Lo que **no** se puede afirmar:

- **Que el traslado sea un parámetro fijo.** En ventanas móviles de 36 meses pasa de cerca de 0,2 a más de 0,5 según el período.
- **Que sea causal.** Hay simultaneidad (la inflación y la depreciación responden a lo mismo: déficit, emisión, expectativas, shocks externos) y variables omitidas (tarifas y precios regulados, salarios, brecha cambiaria, tasa de interés, inflación internacional). Un análisis serio del traslado necesita esas variables y, de ser posible, un shock exógeno al tipo de cambio.
- **Qué pasó con cada rubro.** El IPC nacional agrega bienes transables, no transables y regulados con efectos muy distintos.

Detalles técnicos: el IPC se toma de la serie 27 del BCRA (variación mensual); el A3500 de la serie 5; ambos son datos oficiales sin ajustes propios. El dólar blue viene de ArgentinaDatos y no es una fuente oficial. Muestra de 96 observaciones mensuales con autocorrelación fuerte: los errores estándar HAC con 3 rezagos son una aproximación y los intervalos de confianza deberían tomarse con cautela. Los puntos de quiebre de los subperíodos son de calendario, no estimados.

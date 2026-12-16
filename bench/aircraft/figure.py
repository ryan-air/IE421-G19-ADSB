"""Plot the held-out estimates without requiring aircraft identifiers."""
import json
from pathlib import Path
import sys
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def plot(results, path):
    series = [('kalman','Kalman','#31476b'),('history','History','#9e5225'),
              ('lstm','LSTM','#976494'),('hybrid','Hybrid','#077b69')]
    fig,axes = plt.subplots(2,2,figsize=(11,7))
    for ax,(key,title) in zip(axes.flat,[('ORD-climb','O’Hare departures'),
                                         ('ORD-descent','O’Hare arrivals'),
                                         ('MDW-climb','Midway departures'),
                                         ('MDW-descent','Midway arrivals')]):
        cells = [results[h]['groups'].get(key) for h in ('30','60','120')]
        for field,name,color in series:
            ax.plot(range(3),[r[field][0] if r else float('nan') for r in cells],
                    label=name,color=color,marker='o',linewidth=2,
                    linestyle='--' if field=='hybrid' else '-')
        ax.set_title(title,loc='left')
        ax.set_xticks(range(3),[f"{h} s · {r['segments'] if r else 0} segments"
                               for h,r in zip((30,60,120),cells)],fontsize=9)
        ax.set_ylabel('Mean 3D error (m)')
        ax.set_ylim(bottom=0)
        ax.spines[['right','top']].set_visible(False)
        ax.grid(axis='y',alpha=.25)
    fig.suptitle('Chicago trajectory forecasts  /  day five, held-out addresses',fontsize=16)
    fig.legend(*axes[0,0].get_legend_handles_labels(),loc='upper center',
               bbox_to_anchor=(.5,.945),ncol=4,frameon=False)
    fig.tight_layout(rect=(0,0,1,.90))
    fig.savefig(path,dpi=160)
    plt.close(fig)


if __name__=='__main__':
    plot(json.loads(Path(sys.argv[1]).read_text()),sys.argv[2])

#nullable enable
using System;
using System.Collections.Generic;
using ZEngine;

// How tight stockings press the legs. The knit draws the leg towards its axis: the elastic band at the upper edge
// digs in, the flesh rolls out just above it, and the thigh and the calf under the nylon get slimmer.
//
// The press is one smooth field over the bind pose. The stockings add it to their own vertices (Stockings.cs),
// the skin gets it from the vertex deformer (SkinPress.cs), so both move together and the skin stays under the
// cloth. Heights and lengths are in model units.
internal sealed class StockingSqueeze
{
    // Shares of the distance from the axis of the leg: how far the skin is drawn in under the band, over the
    // thigh, at the knee, round the calf and above the ankle, and how far the flesh above the band rolls out.
    const float Band=.070f, Thigh=.050f, Knee=.019f, Calf=.048f, Shin=.025f, Roll=.020f;
    // A fuller thigh or calf is pressed harder, a thinner one less.
    const float Fullness=.35f;
    // Where the press begins above the ankle, and heights round the upper edge of the knit.
    const float Ankle=.085f, Edge=-.002f, Crest=.009f, End=.035f;
    // The very edge of the knit is pressed as the skin this much higher is: the mesh of the skin is coarser than
    // the knit and would otherwise come through the edge.
    const float Lip=.0018f;
    // Where the leg is pressed the knit is drawn in a little less than the skin, so that the skin does not show
    // through it at the knee and over a full thigh.
    const float Slack=.009f;

    // The axis of a leg and how wide the leg is, from the rings of its stocking.
    internal sealed class Axis
    {
        readonly float[] height, x, z, reach;
        // The upper edge of the knit.
        internal readonly float Top;
        // Share of the roll above the band that no garment holds down.
        internal float Open=1;

        internal Axis(float3[] points,int[] grid,int rings,int sectors)
        {
            var h=new List<float>();var cx=new List<float>();var cz=new List<float>();var r=new List<float>();
            for(int ring=1;ring<rings;ring++)
            {
                float3 centre=default;
                for(int s=0;s<sectors;s++) centre+=points[grid[ring*sectors+s]]/sectors;
                // The rings of the foot are not level: the press does not reach them.
                if(centre.y<Ankle-.02f || h.Count>0 && centre.y<=h[^1]) continue;
                float wide=0;
                for(int s=0;s<sectors;s++)
                {
                    var from=points[grid[ring*sectors+s]]-centre;
                    wide=MathF.Max(wide,MathF.Sqrt(from.x*from.x+from.z*from.z));
                }
                h.Add(centre.y);cx.Add(centre.x);cz.Add(centre.z);r.Add(wide);
            }
            height=h.ToArray();x=cx.ToArray();z=cz.ToArray();reach=r.ToArray();
            Top=height[^1];
        }

        // Middle of the leg and its greatest radius at a height; held level beyond the ends.
        internal (float X,float Z,float Reach) At(float y)
        {
            int i=Array.BinarySearch(height,y);
            if(i<0) i=~i;
            if(i<=0) return (x[0],z[0],reach[0]);
            if(i>=height.Length) return (x[^1],z[^1],reach[^1]);
            float t=(y-height[i-1])/(height[i]-height[i-1]);
            return (math.lerp(x[i-1],x[i],t),math.lerp(z[i-1],z[i],t),math.lerp(reach[i-1],reach[i],t));
        }
    }

    readonly Axis[] axes;
    float thigh=1, calf=1;
    bool worn;

    // Changes with everything that moves the skin.
    internal int Version { get; private set; }

    internal StockingSqueeze(Axis[] axes)=>this.axes=axes;

    // The leg a point of the body lies on within reach of the press, -1 for none.
    internal int Leg(float3 p)
    {
        for(int leg=0;leg<axes.Length;leg++)
        {
            var axis=axes[leg];
            if(p.y<=Ankle || p.y>=axis.Top+End) continue;
            var (x,z,reach)=axis.At(p.y);
            // The hands hang beside the thighs: only what is close to the axis is the leg.
            float dx=p.x-x,dz=p.z-z,far=reach*1.35f+.004f;
            if(p.x*x>0 && dx*dx+dz*dz<=far*far) return leg;
        }
        return -1;
    }

    // How strongly the thigh and the calf are pressed, by how full the shapes of the body make them.
    internal void Fit(CharacterShapes shapes)
    {
        thigh=1+Fullness*shapes.Value("Обхват бедра");
        calf=1+Fullness*shapes.Value("Икры");
        Version++;
    }

    internal void Show(bool shown){if(shown!=worn){worn=shown;Version++;}}

    internal void SetOpen(int leg,float open){if(axes[leg].Open!=open){axes[leg].Open=open;Version++;}}

    // Share of the distance to the axis by which a point at this height is drawn in; negative where it rolls out.
    float Share(Axis axis,float y)
    {
        float top=axis.Top,band=Band*thigh,soft=Thigh*thigh,round=Calf*calf,roll=-Roll*thigh*axis.Open;
        Span<(float Height,float Share)> knots=stackalloc (float,float)[]
        {
            (Ankle,0),(.125f,Shin),(.200f,round),(.252f,round),(.312f,Knee),(.360f,soft*.8f),
            (top-.056f,soft),(top-.034f,band),(top+Edge,band),(top+Crest,roll),(top+End,0),
        };
        if(y<=knots[0].Height) return 0;
        for(int i=1;i<knots.Length;i++)
        {
            if(y>=knots[i].Height) continue;
            float t=(y-knots[i-1].Height)/(knots[i].Height-knots[i-1].Height);
            return math.lerp(knots[i-1].Share,knots[i].Share,t*t*(3-2*t));
        }
        return 0;
    }

    // Offset of a vertex of a stocking.
    internal float3 Knit(int leg,float3 point) => At(leg,point,default,Lip,Slack).Offset;

    // Offset of a point of the bind pose on a leg, and the change of the normal there. The point is pressed as
    // one `higher` above it.
    (float3 Offset,float3 Turn) At(int leg,float3 point,float3 normal,float higher=0,float slack=0)
    {
        var axis=axes[leg];
        var (x,z,_)=axis.At(point.y);
        // Nothing crosses the middle of the body, where the two thighs meet.
        float side=math.saturate(MathF.Abs(point.x)/.012f);
        float share=Share(axis,point.y+higher)*side;
        share-=slack*math.saturate(share/.02f);
        const float step=.001f;
        float slope=(Share(axis,point.y+step)-Share(axis,point.y-step))/(2*step)*side;
        var from=new float3(point.x-x,0,point.z-z);
        // The normal of the narrowed surface: it leans with the change of the press along the leg.
        var leaning=math.normalizesafe(new float3(normal.x*(1+share),
            normal.y+slope*(normal.x*from.x+normal.z*from.z),normal.z*(1+share)),normal);
        return (-from*share,leaning-normal);
    }

    // Offset of a vertex of the skin on a leg and the change of its normal; nothing without stockings.
    internal (float3 Offset,float3 Turn) Press(int leg,float3 point,float3 normal) =>
        worn ? At(leg,point,normal) : default;
}

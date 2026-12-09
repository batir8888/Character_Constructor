#nullable enable
using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using ZEngine;

// How the underwear presses the body: the skin sinks a little under the elastic bands and rolls out beside them.
//
// The press is computed once for the bind pose at the points of the skin, from the vertices of the underwear
// meshes: how far a point lies from the nearest band along the skin and whether cloth covers it. It is then
// evened out over the mesh, which is much coarser than the bands. The underwear takes the movement of the skin
// under each of its vertices (SkinPress.cs), so it stays as far over the skin as it was modelled. Lengths are in
// model units.
internal sealed class UnderwearSqueeze
{
    // How deep the skin sinks under a band and how high it rolls out beside it, before the evening out.
    const float Depth=.0028f, Roll=.0012f;
    // Passes of the evening out: each moves a point half the way to the mean of its neighbours.
    const int Passes=2;
    // Along the skin from a band: the full depth, then on the bare side the level of the skin, the crest of the
    // roll and its end; under the cloth the depth fades out on its own.
    const float Flat=.0025f, Level=.0070f, Crest=.0125f, End=.0270f, Fade=.0170f;
    // A vertex of the underwear this close along the skin covers it.
    const float Covered=.0042f;
    // Heights of a vertex of the underwear over the skin under it.
    const float Below=-.006f, Above=.012f;

    // The vertices of one of the two pieces.
    internal sealed class Piece
    {
        internal readonly List<float3> Points=new(), Normals=new();
        // Whether a vertex belongs to an elastic band.
        internal readonly List<bool> Band=new();
        // Bands above this height make the upper edge: all of them press with Upper, the rest with Lower.
        internal float Border, Upper, Lower;
        // Towards the middle of the body the lower bands let go from this far off it: leg openings meet there
        // between the thighs, which must keep their shape. Zero for bands that run across the middle.
        internal float Parting;
    }

    // The press of one piece on the points of the skin.
    sealed class Field
    {
        // Depth (not positive) and the roll (not negative) of the upper edge and of the lower ones.
        internal float[] Sink=null!, Upper=null!, Lower=null!;
        internal bool Shown;
        // Shares of the roll that no garment holds down.
        internal float OpenUpper=1, OpenLower=1;
    }

    readonly Field[] fields;

    // Changes with everything that moves the skin.
    internal int Version { get; private set; }

    // The skin is given as points, their normals and the triangles between them.
    internal UnderwearSqueeze(float3[] points,float3[] normals,int[] triangles,Piece[] pieces)
    {
        fields=new Field[pieces.Length];
        for(int i=0;i<pieces.Length;i++)
        {
            fields[i]=Press(points,normals,pieces[i]);
            foreach(var values in new[]{fields[i].Sink,fields[i].Upper,fields[i].Lower}) Even(values,triangles);
        }
    }

    static void Even(float[] values,int[] triangles)
    {
        var sum=new float[values.Length];var count=new int[values.Length];
        for(int pass=0;pass<Passes;pass++)
        {
            Array.Clear(sum);Array.Clear(count);
            for(int t=0;t<triangles.Length;t+=3)
                for(int k=0;k<3;k++)
                {
                    int a=triangles[t+k],b=triangles[t+(k+1)%3],c=triangles[t+(k+2)%3];
                    sum[a]+=values[b]+values[c];count[a]+=2;
                }
            for(int p=0;p<values.Length;p++)
                if(count[p]>0) values[p]=.5f*(values[p]+sum[p]/count[p]);
        }
    }

    // Whether any piece can ever move this point of the skin.
    internal bool Reaches(int point)
    {
        foreach(var field in fields)
            if(field.Sink[point]!=0 || field.Upper[point]!=0 || field.Lower[point]!=0) return true;
        return false;
    }

    internal void Wear(int piece,bool shown,float openUpper=1,float openLower=1)
    {
        var field=fields[piece];
        if(field.Shown==shown && field.OpenUpper==openUpper && field.OpenLower==openLower) return;
        field.Shown=shown;field.OpenUpper=openUpper;field.OpenLower=openLower;
        Version++;
    }

    // Height by which a point of the skin moves along its normal.
    internal float Height(int point)
    {
        float height=0;
        foreach(var field in fields)
            if(field.Shown) height+=field.Sink[point]+field.Upper[point]*field.OpenUpper+field.Lower[point]*field.OpenLower;
        return height;
    }

    static float Smooth(float from,float to,float x)
    {
        float t=math.saturate((x-from)/(to-from));
        return t*t*(3-2*t);
    }

    static Field Press(float3[] points,float3[] normals,Piece piece)
    {
        var field=new Field{Sink=new float[points.Length],Upper=new float[points.Length],Lower=new float[points.Length]};
        var near=new Cells(piece.Points,End);
        var low=new float3(float.MaxValue);var high=new float3(float.MinValue);
        foreach(var q in piece.Points){low=math.min(low,q);high=math.max(high,q);}
        // Each point of the skin is found on its own, so they are shared between the cores on desktop.
        // On browser-wasm, synchronous Parallel.For on the main thread can exhaust the fixed pthread pool and deadlock.
        void Compute(int v)
        {
            var p=points[v];var n=normals[v];
            if(math.any(p<low-End) || math.any(p>high+End)) return;
            float best=End*End;int found=-1;bool covered=false;
            foreach(int i in near.Around(p))
            {
                var to=piece.Points[i]-p;
                float up=math.dot(to,n);
                // The underwear lies over the skin it belongs to and faces the same way: an arm or the other
                // thigh close by is left alone.
                if(up<Below || up>Above || math.dot(piece.Normals[i],n)<.2f) continue;
                float along=math.lengthsq(to-n*up);
                if(along<Covered*Covered) covered=true;
                if(piece.Band[i] && along<best){best=along;found=i;}
            }
            if(found<0) return;
            float distance=MathF.Sqrt(best);
            float upper=Smooth(piece.Border-.004f,piece.Border+.004f,piece.Points[found].y);
            float strength=math.lerp(piece.Lower,piece.Upper,upper);
            if(piece.Parting>0) strength*=math.lerp(Smooth(.004f,piece.Parting,MathF.Abs(p.x)),1,upper);
            if(covered) field.Sink[v]=-Depth*strength*(1-Smooth(Flat,Fade,distance));
            else if(distance<Level) field.Sink[v]=-Depth*strength*(1-Smooth(Flat,Level,distance));
            else
            {
                float roll=Roll*strength*(distance<Crest ? Smooth(Level,Crest,distance) : 1-Smooth(Crest,End,distance));
                field.Upper[v]=roll*upper;field.Lower[v]=roll*(1-upper);
            }
        }
        if(OperatingSystem.IsBrowser())
            for(int v=0;v<points.Length;v++) Compute(v);
        else
            Parallel.For(0,points.Length,Compute);
        return field;
    }
}

// Points sorted into cubes, to find the ones near a place.
internal sealed class Cells
{
    readonly Dictionary<(int,int,int),List<int>> cells=new();
    readonly float size;

    internal Cells(IReadOnlyList<float3> points,float size)
    {
        this.size=size;
        for(int i=0;i<points.Count;i++)
        {
            var key=At(points[i]);
            if(!cells.TryGetValue(key,out var list)) cells.Add(key,list=new());
            list.Add(i);
        }
    }

    (int,int,int) At(float3 p)=>((int)MathF.Floor(p.x/size),(int)MathF.Floor(p.y/size),(int)MathF.Floor(p.z/size));

    // Items of the cube of the place and of the cubes touching it.
    internal IEnumerable<int> Around(float3 place)
    {
        var (x,y,z)=At(place);
        for(int i=x-1;i<=x+1;i++)
        for(int j=y-1;j<=y+1;j++)
        for(int k=z-1;k<=z+1;k++)
            if(cells.TryGetValue((i,j,k),out var list))
                foreach(int item in list) yield return item;
    }
}

#nullable enable
using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using ZEngine;

// The vertex deformer of the skin and of the underwear. It belongs here alone: a second SetDeformer on a mesh
// would drop the first one. The skin gets the sum of what the stockings (StockingSqueeze.cs) and the underwear
// (UnderwearSqueeze.cs) press; the underwear moves with the skin under it.
internal sealed class SkinPress
{
    // The underwear sinks by this share less than the skin does. Its mesh is much finer than that of the skin,
    // so the skin moving as far would come through the edges of the bands here and there.
    const float Slack=.2f;

    // The meshes of one piece of underwear.
    internal sealed class Cloth
    {
        internal SkinnedMeshRenderer[] Meshes=Array.Empty<SkinnedMeshRenderer>();
        // The meshes that are elastic bands.
        internal Func<SkinnedMeshRenderer,bool> Band=_=>false;
        // Bands above this height press with Upper, the rest with Lower.
        internal float Border, Upper=1, Lower=1;
        // From how far off the middle of the body the lower bands let go towards it (UnderwearSqueeze.Piece).
        internal float Parting;
    }

    // A deformed mesh: one node of the deformer for each vertex that can move.
    class Part
    {
        internal SkinnedMeshRenderer Renderer=null!;
        internal int[] Vertices=null!, Nodes=null!;
        internal float[] One=null!;
        internal float3[] Offsets=null!, Turns=null!;

        internal void Make(SkinnedMeshRenderer renderer,int[] vertices)
        {
            int n=vertices.Length;
            Renderer=renderer;Vertices=vertices;Nodes=Enumerable.Range(0,n).ToArray();
            One=Enumerable.Repeat(1f,n).ToArray();Offsets=new float3[n];Turns=new float3[n];
        }
    }

    sealed class SkinPart : Part
    {
        // Of each node: the point of the skin, the leg it may be pressed on (-1 for none) and the vertex.
        internal int[] Points=null!, Legs=null!;
        internal float3[] Rest=null!, Normals=null!;
    }

    sealed class ClothPart : Part
    {
        // The points of the skin each vertex moves with and their shares: those of vertex v stand from First[v]
        // up to First[v+1].
        internal int[] First=null!, Under=null!;
        internal float[] Shares=null!;
    }

    readonly StockingSqueeze stockings;
    readonly UnderwearSqueeze underwear;
    readonly List<SkinPart> skin=new();
    readonly List<ClothPart> cloth=new();
    // The skin as one surface: vertices that parts of the body repeat are one point.
    readonly float3[] points, normals;
    readonly int[] triangles;
    // Movement of every point under the underwear, what of it the underwear takes, and the change of the normal.
    readonly float3[] moved, followed, turned, plain, pressed;
    readonly float outward=1;
    int seenStockings=-1, seenUnderwear=-1;

    internal SkinPress(SkinnedMeshRenderer[] body,Cloth[] pieces,StockingSqueeze stockings)
    {
        this.stockings=stockings;
        var places=new Dictionary<(int,int,int),int>();
        var welded=new List<float3>();var facing=new List<float3>();var corners=new List<int>();
        var meshes=new List<(SkinnedMeshRenderer Renderer,float3[] Points,float3[] Normals,int[] Point)>();
        foreach(var renderer in body)
        {
            var (rest,normal)=Read(renderer);
            var point=new int[rest.Length];
            for(int v=0;v<rest.Length;v++)
            {
                var p=rest[v];
                var key=((int)MathF.Round(p.x*1e5f),(int)MathF.Round(p.y*1e5f),(int)MathF.Round(p.z*1e5f));
                if(!places.TryGetValue(key,out point[v]))
                {
                    places.Add(key,point[v]=welded.Count);
                    welded.Add(p);facing.Add(default);
                }
                facing[point[v]]+=normal[v];
            }
            var indices=new int[renderer.indexCount];
            if(renderer.GetTriangles(indices)!=indices.Length) throw Unreadable();
            foreach(int i in indices) corners.Add(point[i]);
            meshes.Add((renderer,rest,normal,point));
        }
        points=welded.ToArray();triangles=corners.ToArray();
        normals=facing.Select(n=>math.normalizesafe(n)).ToArray();
        moved=new float3[points.Length];followed=new float3[points.Length];turned=new float3[points.Length];
        plain=new float3[points.Length];pressed=new float3[points.Length];
        Normals(points,plain);
        float agreement=0;
        for(int p=0;p<points.Length;p+=31) agreement+=math.dot(normals[p],plain[p]);
        if(agreement<0){outward=-1;for(int p=0;p<plain.Length;p++) plain[p]=-plain[p];}

        var clothMeshes=new List<(SkinnedMeshRenderer Renderer,float3[] Points)>();
        var shapes=new UnderwearSqueeze.Piece[pieces.Length];
        for(int i=0;i<pieces.Length;i++)
        {
            var piece=new UnderwearSqueeze.Piece{Border=pieces[i].Border,Upper=pieces[i].Upper,Lower=pieces[i].Lower,
                Parting=pieces[i].Parting};
            foreach(var renderer in pieces[i].Meshes)
            {
                var (rest,normal)=Read(renderer);
                piece.Points.AddRange(rest);piece.Normals.AddRange(normal);
                piece.Band.AddRange(Enumerable.Repeat(pieces[i].Band(renderer),rest.Length));
                clothMeshes.Add((renderer,rest));
            }
            shapes[i]=piece;
        }
        underwear=new UnderwearSqueeze(points,normals,triangles,shapes);

        // The skin moves where either press can reach it; its normals change one triangle further.
        var reached=new bool[points.Length];
        for(int p=0;p<points.Length;p++) reached[p]=underwear.Reaches(p);
        var turning=(bool[])reached.Clone();
        for(int t=0;t<triangles.Length;t+=3)
            if(reached[triangles[t]] || reached[triangles[t+1]] || reached[triangles[t+2]])
                for(int k=0;k<3;k++) turning[triangles[t+k]]=true;
        foreach(var (renderer,rest,normal,point) in meshes)
        {
            var found=new List<(int Vertex,int Leg)>();
            for(int v=0;v<rest.Length;v++)
            {
                int leg=stockings.Leg(rest[v]);
                if(leg>=0 || turning[point[v]]) found.Add((v,leg));
            }
            if(found.Count==0) continue;
            var part=new SkinPart();
            part.Make(renderer,found.Select(f=>f.Vertex).ToArray());
            part.Legs=found.Select(f=>f.Leg).ToArray();
            part.Points=found.Select(f=>point[f.Vertex]).ToArray();
            part.Rest=found.Select(f=>rest[f.Vertex]).ToArray();
            part.Normals=found.Select(f=>normal[f.Vertex]).ToArray();
            skin.Add(part);
        }
        var surface=new Surface(points,triangles);
        foreach(var (renderer,rest) in clothMeshes)
        {
            var part=new ClothPart();
            part.Make(renderer,Enumerable.Range(0,rest.Length).ToArray());
            var found=new (int Point,float Share)[rest.Length][];
            if(OperatingSystem.IsBrowser())
                for(int v=0;v<rest.Length;v++) found[v]=surface.Under(rest[v]);
            else
                Parallel.For(0,rest.Length,v=>found[v]=surface.Under(rest[v]));
            part.First=new int[rest.Length+1];
            for(int v=0;v<rest.Length;v++) part.First[v+1]=part.First[v]+found[v].Length;
            part.Under=found.SelectMany(f=>f.Select(e=>e.Point)).ToArray();
            part.Shares=found.SelectMany(f=>f.Select(e=>e.Share)).ToArray();
            cloth.Add(part);
        }
    }

    static InvalidOperationException Unreadable() => new("Не прочитана сетка для обтягивания тела");

    static (float3[] Points,float3[] Normals) Read(SkinnedMeshRenderer renderer)
    {
        int n=renderer.vertexCount;
        var rest=new float3[n];var normals=new float3[n];
        if(renderer.GetVertices(rest)!=n || renderer.GetNormals(normals)!=n) throw Unreadable();
        return (rest,normals);
    }

    // Normals of the welded skin standing at the given places.
    void Normals(float3[] places,float3[] into)
    {
        Array.Clear(into);
        for(int t=0;t<triangles.Length;t+=3)
        {
            int a=triangles[t],b=triangles[t+1],c=triangles[t+2];
            var face=math.cross(places[b]-places[a],places[c]-places[a])*outward;
            into[a]+=face;into[b]+=face;into[c]+=face;
        }
        for(int p=0;p<into.Length;p++) into[p]=math.normalizesafe(into[p]);
    }

    // The pieces of underwear that are drawn, in the order they were given.
    internal void Wear(int piece,bool shown,float openUpper=1,float openLower=1) =>
        underwear.Wear(piece,shown,openUpper,openLower);

    // Moves the skin and the underwear. A deformer is lost with its mesh, so it is bound again when it has gone.
    internal void Tick()
    {
        bool worn=seenUnderwear!=underwear.Version;
        bool pulled=worn || seenStockings!=stockings.Version;
        if(worn)
        {
            for(int p=0;p<points.Length;p++)
            {
                float height=underwear.Height(p);
                moved[p]=normals[p]*height;
                followed[p]=normals[p]*(height<0 ? height*(1-Slack) : height);
                turned[p]=points[p]+moved[p];
            }
            Normals(turned,pressed);
            for(int p=0;p<points.Length;p++) turned[p]=pressed[p]-plain[p];
        }
        foreach(var part in skin)
        {
            if(!Bound(part) && !pulled) continue;
            for(int i=0;i<part.Nodes.Length;i++)
            {
                int p=part.Points[i];
                var offset=moved[p];var turn=turned[p];
                if(part.Legs[i]>=0)
                {
                    var (squeezed,leaning)=stockings.Press(part.Legs[i],part.Rest[i],part.Normals[i]);
                    offset+=squeezed;turn+=leaning;
                }
                part.Offsets[i]=offset;part.Turns[i]=turn;
            }
            part.Renderer.SetDeformerOffsets(part.Offsets,part.Turns);
        }
        foreach(var part in cloth)
        {
            if(!Bound(part) && !worn) continue;
            for(int v=0;v<part.Nodes.Length;v++)
            {
                float3 offset=default,turn=default;
                for(int k=part.First[v];k<part.First[v+1];k++)
                {
                    offset+=followed[part.Under[k]]*part.Shares[k];
                    turn+=turned[part.Under[k]]*part.Shares[k];
                }
                part.Offsets[v]=offset;part.Turns[v]=turn;
            }
            part.Renderer.SetDeformerOffsets(part.Offsets,part.Turns);
        }
        seenStockings=stockings.Version;seenUnderwear=underwear.Version;
    }

    // Binds the deformer if the mesh has none; true when it had to.
    static bool Bound(Part part)
    {
        if(part.Renderer.deformerNodeCount==part.Nodes.Length) return false;
        part.Renderer.SetDeformer(part.Nodes.Length,part.Vertices,part.Nodes,part.One);
        return true;
    }

    // Finds what of the skin a point near it moves with.
    sealed class Surface
    {
        const float Cell=.012f;
        // Places of the skin up to this much farther than the closest one still have a share. The underwear lies
        // over folds too, where the closest place jumps from one side to the other between neighbouring vertices:
        // a band and the cloth under it would then part.
        const float Reach=.0055f;
        readonly float3[] points;
        readonly int[] triangles;
        // Triangles by the cubes their bounds cross.
        readonly Dictionary<(int,int,int),List<int>> cells=new();

        internal Surface(float3[] points,int[] triangles)
        {
            this.points=points;this.triangles=triangles;
            for(int t=0;t<triangles.Length;t+=3)
            {
                float3 a=points[triangles[t]],b=points[triangles[t+1]],c=points[triangles[t+2]];
                var (x0,y0,z0)=At(math.min(a,math.min(b,c)));
                var (x1,y1,z1)=At(math.max(a,math.max(b,c)));
                for(int x=x0;x<=x1;x++)
                for(int y=y0;y<=y1;y++)
                for(int z=z0;z<=z1;z++)
                {
                    if(!cells.TryGetValue((x,y,z),out var list)) cells.Add((x,y,z),list=new());
                    list.Add(t);
                }
            }
        }

        static (int,int,int) At(float3 p)=>
            ((int)MathF.Floor(p.x/Cell),(int)MathF.Floor(p.y/Cell),(int)MathF.Floor(p.z/Cell));

        // The points of the skin and the shares with which a vertex standing at p moves with them. The shares
        // change evenly with p.
        internal (int Point,float Share)[] Under(float3 p)
        {
            float nearest=Distance(p);
            float far=nearest+Reach;
            var (x0,y0,z0)=At(p-far);
            var (x1,y1,z1)=At(p+far);
            var seen=new HashSet<int>();
            var shares=new Dictionary<int,float>();
            float sum=0;
            for(int x=x0;x<=x1;x++)
            for(int y=y0;y<=y1;y++)
            for(int z=z0;z<=z1;z++)
            {
                if(!cells.TryGetValue((x,y,z),out var list)) continue;
                foreach(int t in list)
                {
                    if(!seen.Add(t)) continue;
                    int a=triangles[t],b=triangles[t+1],c=triangles[t+2];
                    var w=Closest(p,points[a],points[b],points[c]);
                    float distance=math.length(p-(points[a]*w.x+points[b]*w.y+points[c]*w.z));
                    if(distance>=far) continue;
                    float weight=1-(distance-nearest)/Reach;
                    weight*=weight;sum+=weight;
                    Add(a,w.x*weight);Add(b,w.y*weight);Add(c,w.z*weight);
                }
            }
            return shares.Where(s=>s.Value>0).OrderBy(s=>s.Key).Select(s=>(s.Key,s.Value/sum)).ToArray();

            void Add(int point,float share){shares.TryGetValue(point,out float before);shares[point]=before+share;}
        }

        // How far the closest place of the skin is.
        float Distance(float3 p)
        {
            var (x,y,z)=At(p);
            float best=float.MaxValue;
            // After the cubes up to `ring` away everything closer than `ring` cubes has been seen.
            for(int ring=1;ring<=40 && (ring==1 || best>(ring-1)*Cell*(ring-1)*Cell);ring++)
            {
                for(int i=x-ring;i<=x+ring;i++)
                for(int j=y-ring;j<=y+ring;j++)
                for(int k=z-ring;k<=z+ring;k++)
                {
                    // The inner cubes were searched by the rings before.
                    if(ring>1 && Math.Max(Math.Abs(i-x),Math.Max(Math.Abs(j-y),Math.Abs(k-z)))<ring) continue;
                    if(!cells.TryGetValue((i,j,k),out var list)) continue;
                    foreach(int t in list)
                    {
                        int a=triangles[t],b=triangles[t+1],c=triangles[t+2];
                        var w=Closest(p,points[a],points[b],points[c]);
                        best=MathF.Min(best,math.lengthsq(p-(points[a]*w.x+points[b]*w.y+points[c]*w.z)));
                    }
                }
            }
            if(best==float.MaxValue) throw new InvalidOperationException("Бельё лежит слишком далеко от тела");
            return MathF.Sqrt(best);
        }

        // Barycentric coordinates of the point of a triangle closest to p.
        static float3 Closest(float3 p,float3 a,float3 b,float3 c)
        {
            float3 ab=b-a,ac=c-a,ap=p-a;
            float d1=math.dot(ab,ap),d2=math.dot(ac,ap);
            if(d1<=0 && d2<=0) return new float3(1,0,0);
            var bp=p-b;
            float d3=math.dot(ab,bp),d4=math.dot(ac,bp);
            if(d3>=0 && d4<=d3) return new float3(0,1,0);
            float vc=d1*d4-d3*d2;
            if(vc<=0 && d1>=0 && d3<=0){float v=d1/(d1-d3);return new float3(1-v,v,0);}
            var cp=p-c;
            float d5=math.dot(ab,cp),d6=math.dot(ac,cp);
            if(d6>=0 && d5<=d6) return new float3(0,0,1);
            float vb=d5*d2-d1*d6;
            if(vb<=0 && d2>=0 && d6<=0){float w=d2/(d2-d6);return new float3(1-w,0,w);}
            float va=d3*d6-d5*d4;
            if(va<=0 && d4-d3>=0 && d5-d6>=0){float w=(d4-d3)/(d4-d3+(d5-d6));return new float3(0,1-w,w);}
            float sum=va+vb+vc;
            if(sum<=0) return new float3(1,0,0);
            return new float3(va/sum,vb/sum,vc/sum);
        }
    }
}
